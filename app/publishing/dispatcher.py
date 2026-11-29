"""Reserva, verifica e despacha publicações da outbox."""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.affiliate.engine import validate_affiliate_url
from app.affiliate.models import AffiliateLink
from app.catalog.models import Listing, Marketplace
from app.core.models_base import utcnow
from app.curation.models import Deal
from app.pricing.models import PriceSnapshot
from app.publishing.config import PublishingConfig
from app.publishing.message import applied_coupon_is_valid, load_message_data, render_message
from app.publishing.models import Channel, Publication
from app.publishing.outbox import is_latest_snapshot
from app.publishing.publishers import (
    ChannelTarget,
    OutgoingMessage,
    PublicationBlocked,
    PublisherRegistry,
)
from app.publishing.reasons import PublishReason as R
from app.publishing.rules import (
    local_day_start,
    next_send_at,
    parse_active_hours,
    retry_delay_s,
    within_active_hours,
)

log = structlog.get_logger(__name__)
_GLOBAL_LIMIT_LOCK = (704527, 2)


@dataclass
class DispatchReport:
    sent: int = 0
    failed: int = 0
    retry: int = 0
    unknown: int = 0
    skipped: Counter[str] = field(default_factory=Counter)

    def as_dict(self) -> dict:
        return {
            "sent": self.sent,
            "failed": self.failed,
            "retry": self.retry,
            "unknown": self.unknown,
            "skipped": dict(self.skipped),
        }


@dataclass(frozen=True)
class _Claim:
    publication_id: int
    listing_id: int
    deal_id: int
    channel_id: int
    previous_status: str
    previous_attempt_at: datetime | None


def _channel_schedule_reason(channel: Channel, cfg: PublishingConfig, now: datetime) -> R | None:
    if not channel.authorized:
        return R.CHANNEL_UNAUTHORIZED
    if channel.paused:
        return R.CHANNEL_PAUSED
    try:
        hours = parse_active_hours(channel.active_hours or {}, cfg.timezone)
    except ValueError:
        return R.INVALID_ACTIVE_HOURS
    if not within_active_hours(hours, now):
        return R.OUTSIDE_ACTIVE_HOURS
    return None


def _claim_reason(
    session: Session, channel: Channel, cfg: PublishingConfig, now: datetime
) -> R | None:
    reason = _channel_schedule_reason(channel, cfg, now)
    if reason:
        return reason

    attempts = select(Publication).where(Publication.channel_id == channel.id)
    if session.scalar(select((attempts.where(Publication.status == "sending")).exists())):
        return R.CHANNEL_BUSY
    day_start = local_day_start(now, ZoneInfo(cfg.timezone))
    used = session.scalar(
        select(func.count())
        .select_from(Publication)
        .where(
            Publication.channel_id == channel.id,
            Publication.status.in_(("sent", "unknown")),
            func.coalesce(Publication.sent_at, Publication.last_attempt_at, Publication.created_at)
            >= day_start,
        )
    )
    if used >= channel.daily_limit:
        return R.DAILY_LIMIT
    last_attempt_at = func.coalesce(Publication.last_attempt_at, Publication.sent_at)
    last = session.execute(
        select(last_attempt_at, Publication.id)
        .where(Publication.channel_id == channel.id, last_attempt_at.is_not(None))
        .order_by(last_attempt_at.desc(), Publication.id.desc())
        .limit(1)
    ).first()
    if last is not None:
        next_at = next_send_at(last[0], last.id, channel.min_interval_s, cfg.rules.jitter_max_s)
        if next_at is not None and next_at > now:
            return R.MIN_INTERVAL
    return None


def _claim(
    session: Session,
    cfg: PublishingConfig,
    now: datetime,
    skipped: Counter[str],
    excluded: set[int],
) -> _Claim | None:
    # Serializa a reserva global. A transação de envio usa apenas locks por canal.
    session.execute(select(func.pg_advisory_xact_lock(*_GLOBAL_LIMIT_LOCK)))
    day_start = local_day_start(now, ZoneInfo(cfg.timezone))
    used = session.scalar(
        select(func.count())
        .select_from(Publication)
        .where(
            or_(
                Publication.status == "sending",
                and_(
                    Publication.status.in_(("sent", "unknown")),
                    func.coalesce(
                        Publication.sent_at, Publication.last_attempt_at, Publication.created_at
                    )
                    >= day_start,
                ),
            )
        )
    )
    if used >= cfg.rules.global_daily_limit:
        skipped[R.GLOBAL_DAILY_LIMIT] += 1
        return None
    while True:
        pub = session.scalars(
            select(Publication)
            .join(Channel, Channel.id == Publication.channel_id)
            .where(
                Publication.status.in_(("pending", "failed_retryable")),
                Publication.scheduled_at <= now,
                Channel.authorized.is_(True),
                Channel.paused.is_(False),
                Publication.channel_id.not_in(excluded),
            )
            .order_by(Publication.scheduled_at, Publication.id)
            .with_for_update(of=Publication, skip_locked=True)
            .limit(1)
        ).first()
        if pub is None:
            return None

        channel = session.get(Channel, pub.channel_id, with_for_update={"skip_locked": True})
        reason = R.CHANNEL_BUSY if channel is None else _claim_reason(session, channel, cfg, now)
        if reason:
            skipped[reason] += 1
            excluded.add(pub.channel_id)
            continue
        claim = _Claim(
            pub.id, pub.listing_id, pub.deal_id, pub.channel_id, pub.status, pub.last_attempt_at
        )
        pub.status = "sending"
        pub.attempts += 1
        pub.last_attempt_at = now
        return claim


def _product_window_end(
    session: Session, pub: Publication, cfg: PublishingConfig, now: datetime
) -> datetime | None:
    if pub.product_id is None or cfg.rules.product_window_hours == 0:
        return None
    window = timedelta(hours=cfg.rules.product_window_hours)
    sent_or_attempted_at = func.coalesce(
        Publication.sent_at, Publication.last_attempt_at, Publication.created_at
    )
    recent = session.scalar(
        select(func.max(sent_or_attempted_at)).where(
            Publication.channel_id == pub.channel_id,
            Publication.product_id == pub.product_id,
            Publication.listing_id != pub.listing_id,
            Publication.status.in_(("sent", "unknown")),
            sent_or_attempted_at > now - window,
        )
    )
    return recent + window if recent is not None else None


def _validate_offer(
    session: Session,
    pub: Publication,
    listing: Listing,
    deal: Deal,
    channel: Channel,
    cfg: PublishingConfig,
    now: datetime,
) -> tuple[str | None, R | None]:
    if deal.status not in ("approved", "published") or deal.listing_id != listing.id:
        return None, R.DEAL_NOT_APPROVED
    snap = session.get(PriceSnapshot, deal.snapshot_id)
    if not is_latest_snapshot(session, snap):
        return None, R.DEAL_SUPERSEDED
    if snap.observed_at < now - timedelta(minutes=cfg.rules.snapshot_max_age_minutes):
        return None, R.SNAPSHOT_STALE
    if not snap.available:
        return None, R.UNAVAILABLE
    if deal.data_origin == "mock" and channel.type != "dry_run":
        return None, R.MOCK_ON_REAL_CHANNEL
    price = snap.final_price if snap.final_price is not None else snap.price
    if price is None or price <= 0 or (pub.final_price is not None and pub.final_price != price):
        return None, R.NO_FINAL_PRICE
    if not applied_coupon_is_valid(session, snapshot=snap, listing=listing, now=now):
        return None, R.COUPON_EXPIRED

    link = (
        session.get(AffiliateLink, pub.affiliate_link_id, with_for_update={"read": True})
        if pub.affiliate_link_id is not None
        else None
    )
    if (
        link is None
        or link.status != "valid"
        or link.deal_id != deal.id
        or link.channel_id != channel.id
    ):
        return None, R.LINK_INVALID
    marketplace = session.get(Marketplace, listing.marketplace_id)
    for url in (link.url, link.short_url):
        if url is None:
            continue
        if validate_affiliate_url(
            url,
            marketplace=marketplace.code,
            data_origin=deal.data_origin,
            channel_type=channel.type,
            cfg=cfg.affiliate,
        ):
            return None, R.LINK_INVALID
    return link.short_url or link.url, None


def _release_claim(pub: Publication, claim: _Claim, reason: R) -> None:
    pub.status = claim.previous_status
    pub.attempts -= 1
    pub.last_attempt_at = claim.previous_attempt_at
    pub.last_error = reason


def _deliver(
    session: Session,
    claim: _Claim,
    publishers: PublisherRegistry,
    cfg: PublishingConfig,
    dry_run: bool,
    is_blocked: Callable[[], bool],
    now: Callable[[], datetime],
) -> str | R | None:
    # Mesma ordem de listing e deal adotada pela curadoria e pelo enqueue.
    listing = session.get(Listing, claim.listing_id, with_for_update=True)
    deal = session.get(Deal, claim.deal_id, with_for_update=True)
    pub = session.get(Publication, claim.publication_id, with_for_update=True)
    if pub is None or pub.status != "sending":
        return None  # o reaper já pode ter encerrado a reserva
    channel = session.get(Channel, claim.channel_id, with_for_update=True)
    at = now()
    reason = R.KILL_SWITCH if is_blocked() else _channel_schedule_reason(channel, cfg, at)
    if reason:
        _release_claim(pub, claim, reason)
        return reason
    if pub.attempts > cfg.rules.max_attempts:
        pub.status, pub.last_error = "failed", R.MAX_ATTEMPTS
        return "failed"

    url, reason = _validate_offer(session, pub, listing, deal, channel, cfg, at)
    if reason is not None:
        pub.status, pub.last_error = "failed", reason
        return "failed"

    snap = session.get(PriceSnapshot, deal.snapshot_id)
    product_window_end = _product_window_end(session, pub, cfg, at)
    if product_window_end is not None:
        reason = R.PRODUCT_RECENTLY_PUBLISHED
        if product_window_end <= snap.observed_at + timedelta(
            minutes=cfg.rules.snapshot_max_age_minutes
        ):
            _release_claim(pub, claim, reason)
            pub.scheduled_at = product_window_end
            return reason
        pub.status, pub.last_error = "failed", reason
        return "failed"

    data = load_message_data(session, deal_id=deal.id, affiliate_url=url, now=at)
    # Use o código cuja aplicação reproduziu o preço na revalidação acima.
    data = replace(
        data, coupon_code=snap.coupon_code if snap.price_with_coupon is not None else None
    )
    rendered = render_message(data, cfg.template_for(channel.type))
    publisher = publishers.resolve(channel.type, dry_run=dry_run)
    target = ChannelTarget(channel.id, channel.type, channel.external_id, channel.name)
    marketplace = session.get(Marketplace, listing.marketplace_id)
    message = OutgoingMessage(
        pub.id,
        pub.idempotency_key,
        rendered.text,
        rendered.image_url,
        url,
        deal.data_origin,
        tuple(cfg.affiliate.allowed_hosts.get(marketplace.code, ())),
    )
    if is_blocked():
        _release_claim(pub, claim, R.KILL_SWITCH)
        return R.KILL_SWITCH
    try:
        result = publisher.send(target, message)
    except PublicationBlocked:
        _release_claim(pub, claim, R.KILL_SWITCH)
        return R.KILL_SWITCH
    except Exception as exc:
        log.exception("publisher_error", publication_id=pub.id, channel_id=channel.id)
        pub.status, pub.last_error = "unknown", f"{R.PUBLISHER_ERROR}: {type(exc).__name__}"
        return "unknown"
    if result.ok:
        pub.status = "sent"
        pub.sent_at = now()
        pub.external_message_id = result.external_message_id
        pub.message = result.sent_text if result.sent_text is not None else rendered.text
        pub.dry_run = publisher.is_dry_run
        pub.last_error = None
        if deal.status == "approved":
            deal.status = "published"
        return "sent"
    if result.retryable:
        if pub.attempts < cfg.rules.max_attempts:
            delay = retry_delay_s(
                pub.attempts, cfg.rules.retry_backoff_base_s, cfg.rules.retry_backoff_max_s
            )
            pub.status = "failed_retryable"
            pub.scheduled_at = now() + timedelta(seconds=max(delay, result.retry_after_s or 0))
            pub.last_error = result.error
            return "retry"
        pub.status, pub.last_error = "failed", R.MAX_ATTEMPTS
    else:
        pub.status = "failed"
        pub.last_error = (
            f"{R.PUBLISHER_REFUSED}: {result.error}" if result.error else R.PUBLISHER_REFUSED
        )
    return "failed"


def dispatch(
    session_factory: Callable[[], Session],
    *,
    publishers: PublisherRegistry,
    cfg: PublishingConfig,
    dry_run: bool,
    is_blocked: Callable[[], bool],
    now: Callable[[], datetime] = utcnow,
) -> DispatchReport:
    """Envia o lote agendado e deixa reservas interrompidas para o reaper."""
    report = DispatchReport()
    excluded: set[int] = set()
    for _ in range(cfg.rules.dispatch_batch_size):
        if is_blocked():
            report.skipped[R.KILL_SWITCH] += 1
            break
        with session_factory() as session, session.begin():
            claim = _claim(session, cfg, now(), report.skipped, excluded)
        if claim is None:
            break
        with session_factory() as session, session.begin():
            outcome = _deliver(session, claim, publishers, cfg, dry_run, is_blocked, now)
        if isinstance(outcome, R):
            report.skipped[outcome] += 1
            if outcome != R.PRODUCT_RECENTLY_PUBLISHED:
                excluded.add(claim.channel_id)
            if outcome == R.KILL_SWITCH:
                break
        elif outcome is not None:
            setattr(report, outcome, getattr(report, outcome) + 1)
    log.info("publishing_dispatch", **report.as_dict())
    return report


def reap(session_factory: Callable[[], Session], *, cfg: PublishingConfig, now: datetime) -> int:
    """Recupera reservas antigas e remove itens vencidos da fila ativa."""
    cutoff = now - timedelta(minutes=cfg.rules.reaper_sending_timeout_minutes)
    with session_factory() as session, session.begin():
        stuck = list(
            session.scalars(
                select(Publication)
                .where(
                    Publication.status == "sending",
                    func.coalesce(Publication.last_attempt_at, Publication.scheduled_at) < cutoff,
                )
                .with_for_update(skip_locked=True)
            )
        )
        for pub in stuck:
            pub.status, pub.last_error = "unknown", R.REAPED_UNKNOWN
        stale = list(
            session.scalars(
                select(Publication)
                .join(Deal, Deal.id == Publication.deal_id)
                .join(PriceSnapshot, PriceSnapshot.id == Deal.snapshot_id)
                .where(
                    Publication.status.in_(("pending", "failed_retryable")),
                    PriceSnapshot.observed_at
                    < now - timedelta(minutes=cfg.rules.snapshot_max_age_minutes),
                )
                .with_for_update(of=Publication, skip_locked=True)
            )
        )
        for pub in stale:
            pub.status, pub.last_error = "failed", R.SNAPSHOT_STALE
    if stuck or stale:
        log.warning("publishing_reap", count=len(stuck), stale=len(stale))
    return len(stuck)
