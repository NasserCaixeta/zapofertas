"""Enfileiramento (outbox) de publicações: deal `approved` × canal elegível.

Contrato com a curadoria (fase 4): só deal `approved` não superado. Cada deal é processado
numa transação própria, com `SELECT … FOR UPDATE` no listing e depois no deal (mesma ordem
da curadoria, que serializa as avaliações pelo listing) — a curadoria não supera o deal
enquanto ele é enfileirado. A publicação é inserida com `ON CONFLICT (idempotency_key) DO
NOTHING`; a chave é `sha256(v1|canal|listing|price_bucket|cupom)` (ver `rules.price_bucket`).

Regras (design §9; parâmetros em `config/publishing.yaml`), por canal:
1. deal mock nunca em canal real (o trigger `publication_guard` também barra);
2. chave já existente → `already_enqueued` (o mesmo listing no mesmo bucket de preço e
   cupom nunca é publicado duas vezes no canal);
3. última publicação do listing no canal (exceto `failed`) → `rules.republish_decision`;
4. outra publicação do mesmo produto no canal (exceto `failed`) há < `product_window_hours`;
5. publicações do canal criadas hoje (fuso da config, exceto `failed`) ≥ `daily_limit`;
6. link de afiliado válido (reaproveitado por deal × canal, ou gerado e persistido).
Canal pausado, não autorizado, fora da janela de horário ou com `active_hours` inválido não
recebe nada (fora da janela a publicação ficaria velha antes de poder sair).
"""

from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import exists, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.affiliate.engine import (
    ChannelRef,
    find_link,
    generate_affiliate_link,
    persist_affiliate_link,
    validate_affiliate_url,
)
from app.catalog.models import Listing, Marketplace
from app.connectors.base import Capability, MarketplaceConnector
from app.curation.models import Deal
from app.pricing.models import PriceSnapshot
from app.publishing.config import PublishingConfig
from app.publishing.models import Channel, Publication
from app.publishing.reasons import PublishReason as R
from app.publishing.rules import (
    LastPublication,
    idempotency_key,
    local_day_start,
    parse_active_hours,
    price_bucket,
    republish_decision,
    within_active_hours,
)

log = structlog.get_logger(__name__)

# PostgreSQL serializa os limites entre CLI, Celery e prévias.
_ENQUEUE_LOCK = (704527, 1)


@dataclass(frozen=True)
class ChannelInfo:
    id: int
    type: str
    name: str
    daily_limit: int


@dataclass(frozen=True)
class PlannedPublication:
    deal_id: int
    channel_id: int
    channel_type: str
    listing_id: int
    idempotency_key: str
    affiliate_url: str


@dataclass
class EnqueueReport:
    created: int = 0
    expired_deals: int = 0
    errors: int = 0
    skipped: Counter[str] = field(default_factory=Counter)
    planned: list[PlannedPublication] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "created": self.created,
            "expired_deals": self.expired_deals,
            "errors": self.errors,
            "skipped": dict(self.skipped),
        }


def eligible_channels(
    session: Session, cfg: PublishingConfig, now: datetime, skipped: Counter[str]
) -> list[ChannelInfo]:
    out: list[ChannelInfo] = []
    for ch in session.scalars(select(Channel).order_by(Channel.id)):
        if not ch.authorized:
            skipped[R.CHANNEL_UNAUTHORIZED] += 1
            continue
        if ch.paused:
            skipped[R.CHANNEL_PAUSED] += 1
            continue
        try:
            hours = parse_active_hours(ch.active_hours or {}, cfg.timezone)
        except ValueError:
            log.warning("channel_invalid_active_hours", channel_id=ch.id)
            skipped[R.INVALID_ACTIVE_HOURS] += 1
            continue
        if not within_active_hours(hours, now):
            skipped[R.OUTSIDE_ACTIVE_HOURS] += 1
            continue
        out.append(ChannelInfo(ch.id, ch.type, ch.name, ch.daily_limit))
    return out


def is_latest_snapshot(session: Session, snap: PriceSnapshot) -> bool:
    newer = session.scalar(
        select(
            exists().where(
                PriceSnapshot.listing_id == snap.listing_id,
                tuple_(PriceSnapshot.observed_at, PriceSnapshot.id)
                > tuple_(snap.observed_at, snap.id),
            )
        )
    )
    return not newer


def _last_publication(session: Session, channel_id: int, listing_id: int) -> LastPublication | None:
    pub = session.scalars(
        select(Publication)
        .where(
            Publication.channel_id == channel_id,
            Publication.listing_id == listing_id,
            Publication.status != "failed",
        )
        .order_by(Publication.created_at.desc(), Publication.id.desc())
        .limit(1)
    ).first()
    if pub is None:
        return None
    return LastPublication(
        at=pub.sent_at or pub.created_at,
        final_price=pub.final_price,
        coupon_code=pub.coupon_code,
        status=pub.status,
    )


def _product_recent(
    session: Session, channel_id: int, product_id: int, listing_id: int, since: datetime
) -> bool:
    return bool(
        session.scalar(
            select(
                exists().where(
                    Publication.channel_id == channel_id,
                    Publication.product_id == product_id,
                    Publication.listing_id != listing_id,
                    Publication.status != "failed",
                    func.coalesce(
                        Publication.sent_at, Publication.last_attempt_at, Publication.created_at
                    )
                    >= since,
                )
            )
        )
    )


def _today_count(session: Session, channel_id: int, since: datetime) -> int:
    return session.scalar(
        select(func.count())
        .select_from(Publication)
        .where(
            Publication.channel_id == channel_id,
            Publication.status != "failed",
            Publication.created_at >= since,
        )
    )


def _link_for(
    session: Session,
    *,
    connector: MarketplaceConnector,
    deal: Deal,
    listing: Listing,
    marketplace: str,
    channel: ChannelInfo,
    cfg: PublishingConfig,
    now: datetime,
) -> tuple[int | None, str | None, R | None]:
    """(affiliate_link_id, url pública, motivo de recusa)."""
    existing = find_link(session, deal.id, channel.id)
    if existing is not None:
        if existing.status != "valid":
            return None, None, R.AFFILIATE_LINK_INVALID
        url = existing.short_url or existing.url
        problem = validate_affiliate_url(
            url,
            marketplace=marketplace,
            data_origin=deal.data_origin,
            channel_type=channel.type,
            cfg=cfg.affiliate,
        )
        if problem is None:
            return existing.id, url, None
        existing.status = "invalid"
        return None, None, R.AFFILIATE_LINK_INVALID
    outcome = generate_affiliate_link(
        connector,
        canonical_url=listing.canonical_url,
        marketplace=marketplace,
        data_origin=deal.data_origin,
        channel=ChannelRef(channel.id, channel.type),
        deal_id=deal.id,
        cfg=cfg.affiliate,
    )
    if not outcome.ok:
        if outcome.url is not None:
            persist_affiliate_link(
                session, outcome, deal_id=deal.id, channel_id=channel.id, now=now
            )
        return None, None, R(outcome.reason)
    link = persist_affiliate_link(session, outcome, deal_id=deal.id, channel_id=channel.id, now=now)
    return link.id, outcome.public_url, None


def _enqueue_deal(
    session: Session,
    deal_id: int,
    channels: list[ChannelInfo],
    *,
    registry: Mapping[str, MarketplaceConnector],
    cfg: PublishingConfig,
    now: datetime,
    report: EnqueueReport,
) -> None:
    listing_id = session.scalar(select(Deal.listing_id).where(Deal.id == deal_id))
    if listing_id is None:
        return
    listing = session.scalars(
        select(Listing)
        .where(Listing.id == listing_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()
    deal = session.scalars(
        select(Deal)
        .where(Deal.id == deal_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()
    if deal.status != "approved":
        report.skipped[R.DEAL_NOT_APPROVED] += 1
        return
    snap = session.get(PriceSnapshot, deal.snapshot_id)
    if not is_latest_snapshot(session, snap):
        report.skipped[R.DEAL_SUPERSEDED] += 1
        return
    final_price = snap.final_price if snap.final_price is not None else snap.price
    if final_price is None or final_price <= 0:
        report.skipped[R.NO_FINAL_PRICE] += 1
        return
    marketplace = session.scalar(
        select(Marketplace.code).where(Marketplace.id == listing.marketplace_id)
    )
    connector = registry.get(marketplace)
    if connector is None or Capability.AFFILIATE_LINK not in connector.capabilities:
        deal.status = "expired"
        deal.rejection_reasons = [*(deal.rejection_reasons or []), R.AFFILIATE_UNSUPPORTED.value]
        report.expired_deals += 1
        log.info("deal_not_publishable", deal_id=deal.id, reason=R.AFFILIATE_UNSUPPORTED.value)
        return

    if connector.data_origin != deal.data_origin:
        report.skipped[R.CONNECTOR_ORIGIN_MISMATCH] += 1
        return

    rules = cfg.rules
    bucket = price_bucket(final_price)
    day_start = local_day_start(now, ZoneInfo(cfg.timezone))
    for channel in channels:
        if deal.data_origin == "mock" and channel.type != "dry_run":
            report.skipped[R.MOCK_ON_REAL_CHANNEL] += 1
            continue
        key = idempotency_key(channel.id, listing.id, bucket, snap.coupon_code)
        if session.scalar(select(exists().where(Publication.idempotency_key == key))):
            report.skipped[R.ALREADY_ENQUEUED] += 1
            continue
        reason = republish_decision(
            _last_publication(session, channel.id, listing.id),
            final_price=final_price,
            coupon_code=snap.coupon_code,
            now=now,
            rules=rules,
        )
        if reason is None and listing.product_id is not None:
            since = now - timedelta(hours=rules.product_window_hours)
            if _product_recent(session, channel.id, listing.product_id, listing.id, since):
                reason = R.PRODUCT_RECENTLY_PUBLISHED
        if reason is None and _today_count(session, channel.id, day_start) >= channel.daily_limit:
            reason = R.DAILY_LIMIT
        if reason is not None:
            report.skipped[reason] += 1
            continue
        link_id, url, reason = _link_for(
            session,
            connector=connector,
            deal=deal,
            listing=listing,
            marketplace=marketplace,
            channel=channel,
            cfg=cfg,
            now=now,
        )
        if reason is not None:
            report.skipped[reason] += 1
            continue
        pub_id = session.scalar(
            pg_insert(Publication)
            .values(
                deal_id=deal.id,
                channel_id=channel.id,
                listing_id=listing.id,
                product_id=listing.product_id,
                affiliate_link_id=link_id,
                idempotency_key=key,
                status="pending",
                attempts=0,
                scheduled_at=now,
                final_price=final_price,
                price_bucket=bucket,
                coupon_code=snap.coupon_code,
                created_at=now,
            )
            .on_conflict_do_nothing(index_elements=[Publication.idempotency_key])
            .returning(Publication.id)
        )
        if pub_id is None:
            report.skipped[R.ALREADY_ENQUEUED] += 1
            continue
        report.created += 1
        report.planned.append(
            PlannedPublication(deal.id, channel.id, channel.type, listing.id, key, url or "")
        )
        log.info(
            "publication_enqueued", publication_id=pub_id, deal_id=deal.id, channel_id=channel.id
        )


def enqueue(
    session_factory: Callable[[], Session],
    *,
    registry: Mapping[str, MarketplaceConnector],
    cfg: PublishingConfig,
    blocked: bool,
    now: datetime,
    plan: bool = False,
) -> EnqueueReport:
    """Enfileira deals aprovados. `plan=True` executa tudo e desfaz (preview)."""
    report = EnqueueReport()
    if blocked:
        report.skipped[R.KILL_SWITCH] += 1
        return report
    since = now - timedelta(minutes=cfg.rules.snapshot_max_age_minutes)
    with session_factory() as session:
        channels = eligible_channels(session, cfg, now, report.skipped)
        deal_ids = list(
            session.scalars(
                select(Deal.id)
                .join(PriceSnapshot, PriceSnapshot.id == Deal.snapshot_id)
                .where(Deal.status == "approved", PriceSnapshot.observed_at >= since)
                .order_by(Deal.score.desc().nulls_last(), Deal.id)
                .limit(cfg.rules.enqueue_batch_size)
            )
        )
    if not channels:
        return report
    with session_factory() as preview_session:
        if plan:
            preview_session.execute(select(func.pg_advisory_xact_lock(*_ENQUEUE_LOCK)))
        for deal_id in deal_ids:
            partial = EnqueueReport()
            try:
                if plan:
                    with preview_session.begin_nested():
                        _enqueue_deal(
                            preview_session,
                            deal_id,
                            channels,
                            registry=registry,
                            cfg=cfg,
                            now=now,
                            report=partial,
                        )
                else:
                    with session_factory() as session, session.begin():
                        session.execute(select(func.pg_advisory_xact_lock(*_ENQUEUE_LOCK)))
                        _enqueue_deal(
                            session,
                            deal_id,
                            channels,
                            registry=registry,
                            cfg=cfg,
                            now=now,
                            report=partial,
                        )
            except Exception:
                report.errors += 1
                log.exception("enqueue_failed", deal_id=deal_id)
                continue
            report.created += partial.created
            report.expired_deals += partial.expired_deals
            report.skipped.update(partial.skipped)
            report.planned.extend(partial.planned)
        if plan:
            preview_session.rollback()
            report.created = 0
    log.info("publishing_enqueue", **report.as_dict())
    return report
