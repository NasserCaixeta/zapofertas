"""Dispatcher com PostgreSQL: envio, revalidação e tentativas ambíguas."""

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.curation.models import Coupon, Deal
from app.publishing.config import load_publishing_config
from app.publishing.dispatcher import dispatch, reap
from app.publishing.models import Publication
from app.publishing.outbox import enqueue
from app.publishing.publishers import DeliveryResult, build_publisher_registry
from tests.db.publishing_helpers import (
    NOW,
    FakeShopee,
    mk_channel,
    mk_deal,
    mk_product,
    new_snapshot,
)


@pytest.fixture
def cfg():
    return load_publishing_config()


@pytest.fixture
def queue(db_session, session_factory, shopee, cfg):
    def create(*, channel=None, **deal_fields):
        channel = channel or mk_channel(db_session)
        deal = mk_deal(db_session, shopee, **deal_fields)
        assert (
            enqueue(
                session_factory, registry={"shopee": FakeShopee()}, cfg=cfg, now=NOW, blocked=False
            ).created
            == 1
        )
        pub = db_session.scalar(select(Publication).where(Publication.deal_id == deal.id))
        return channel, deal, pub

    return create


@pytest.fixture
def run(session_factory, cfg):
    def invoke(*, publishers=None, dry_run=True, is_blocked=lambda: False, now=NOW, config=None):
        return dispatch(
            session_factory,
            publishers=publishers or build_publisher_registry(),
            cfg=config or cfg,
            dry_run=dry_run,
            is_blocked=is_blocked,
            now=lambda: now,
        )

    return invoke


@pytest.mark.parametrize("channel_type", ["dry_run", "whatsapp_group"])
def test_dispatch_sends_once(db_session, queue, run, channel_type):
    ch = mk_channel(db_session, channel_type)
    _, deal, pub = queue(channel=ch)
    assert run().sent == 1
    assert run().sent == 0
    db_session.expire_all()
    assert pub.status == "sent" and pub.attempts == 1 and pub.dry_run
    assert "Publicidade | Preço sujeito a alteração." in pub.message
    assert pub.external_message_id.startswith(f"dryrun-{pub.id}-")
    assert db_session.get(Deal, deal.id).status == "published"


def test_reaper_marks_only_overdue_and_never_resends(db_session, session_factory, cfg, queue, run):
    ch, _, old = queue()
    _, _, recent = queue(channel=ch)
    for pub in (old, recent):
        pub.status = "sending"
        pub.attempts = 1
        pub.last_attempt_at = NOW
    old.last_attempt_at -= timedelta(minutes=cfg.rules.reaper_sending_timeout_minutes + 1)
    db_session.flush()
    assert reap(session_factory, cfg=cfg, now=NOW) == 1
    assert run().sent == 0
    db_session.expire_all()
    assert old.status == "unknown" and old.last_error == "reaped_unknown"
    assert recent.status == "sending"


@pytest.mark.parametrize(
    "change, expected",
    [
        ("new", "deal_superseded"),
        ("old", "snapshot_stale"),
        ("unavailable", "unavailable"),
        ("link", "link_invalid"),
        ("expired", "deal_not_approved"),
        ("coupon", "coupon_expired"),
    ],
)
def test_dispatch_revalidates_offer(db_session, shopee, queue, run, change, expected):
    fields = {}
    if change == "coupon":
        fields = {"coupon_code": "TECH", "coupon_price": "650"}
        db_session.add(
            Coupon(
                marketplace_id=shopee.id,
                code="TECH",
                discount_value=Decimal("25"),
                is_public=True,
                data_origin="real",
            )
        )
    _, deal, pub = queue(**fields)
    now = NOW
    if change == "new":
        new_snapshot(db_session, deal.listing, at=NOW + timedelta(seconds=1))
        now += timedelta(seconds=1)
    elif change == "old":
        now += timedelta(hours=2)
    elif change == "unavailable":
        deal.snapshot.available = False
    elif change == "link":
        pub.affiliate_link.short_url = "https://example.com"
    elif change == "expired":
        deal.status = "expired"
    db_session.flush()
    assert run(now=now).failed == 1
    db_session.refresh(pub)
    assert pub.status == "failed" and pub.last_error == expected


def test_kill_switch_between_claim_and_send_restores_attempt(db_session, queue, run):
    _, _, pub = queue()
    checks = iter([False, True, True])
    assert run(is_blocked=lambda: next(checks)).skipped["kill_switch"] == 1
    db_session.refresh(pub)
    assert pub.status == "pending" and pub.attempts == 0 and pub.last_attempt_at is None
    assert run().sent == 1


class StubPublisher:
    is_dry_run = True

    def __init__(self, result):
        self.result = result

    def send(self, channel, message):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def test_dispatch_retries_certain_failure_and_stops(db_session, cfg, queue, run):
    ch = mk_channel(db_session, "whatsapp_group")
    _, _, pub = queue(channel=ch)
    registry = build_publisher_registry()
    registry.register(ch.type, StubPublisher(DeliveryResult(ok=False, retryable=True)))
    now = NOW
    for _ in range(cfg.rules.max_attempts - 1):
        assert run(publishers=registry, dry_run=False, now=now).retry == 1
        db_session.refresh(pub)
        assert pub.scheduled_at > now
        assert run(publishers=registry, dry_run=False, now=now).retry == 0
        now = pub.scheduled_at
    assert run(publishers=registry, dry_run=False, now=now).failed == 1
    db_session.refresh(pub)
    assert pub.status == "failed" and pub.last_error == "max_attempts"


def test_dispatch_does_not_retry_ambiguous_exception(db_session, queue, run):
    ch = mk_channel(db_session, "whatsapp_group")
    _, _, pub = queue(channel=ch)
    registry = build_publisher_registry()
    registry.register(ch.type, StubPublisher(RuntimeError("resposta perdida")))
    assert run(publishers=registry, dry_run=False).unknown == 1
    db_session.refresh(pub)
    assert pub.status == "unknown" and pub.last_error.startswith("publisher_error")
    assert run(publishers=registry, dry_run=False).sent == 0


def test_reaper_recovers_legacy_sending_without_attempt_time(
    db_session, session_factory, cfg, queue, run
):
    ch, _, old = queue()
    _, _, ready = queue(channel=ch)
    old.status = "sending"
    old.scheduled_at = NOW - timedelta(minutes=cfg.rules.reaper_sending_timeout_minutes + 1)
    db_session.flush()
    assert run().skipped["channel_busy"] == 1
    assert reap(session_factory, cfg=cfg, now=NOW) == 1
    assert run().sent == 1
    db_session.expire_all()
    assert old.status == "unknown" and ready.status == "sent"


def test_legacy_sent_counts_toward_channel_limit(db_session, queue, run):
    ch, _, sent = queue()
    _, _, ready = queue(channel=ch)
    sent.status = "sent"
    sent.sent_at = NOW
    ch.daily_limit = 1
    db_session.flush()
    assert run().skipped["daily_limit"] == 1
    db_session.refresh(ready)
    assert ready.status == "pending" and ready.attempts == 0


def test_dispatch_enforces_channel_spacing(db_session, cfg, queue, run):
    ch, _, _ = queue()
    _, _, ready = queue(channel=ch)
    ch.min_interval_s = 30
    db_session.flush()
    assert run().sent == 1
    assert run(now=NOW + timedelta(seconds=29)).skipped["min_interval"] == 1
    assert run(now=NOW + timedelta(seconds=30 + cfg.rules.jitter_max_s)).sent == 1
    db_session.refresh(ready)
    assert ready.status == "sent"


def test_dispatch_waits_when_channel_closes_after_enqueue(db_session, queue, run):
    channel, _, publication = queue()
    start = NOW + timedelta(hours=1)
    end = start + timedelta(minutes=1)
    channel.active_hours = {
        "start": start.strftime("%H:%M"),
        "end": end.strftime("%H:%M"),
        "tz": "UTC",
    }
    db_session.flush()
    assert run().skipped["outside_active_hours"] == 1
    db_session.refresh(publication)
    assert publication.status == "pending" and publication.attempts == 0


def test_whatsapp_delivery_refused_without_real_publisher(db_session, queue, run):
    channel = mk_channel(db_session, "whatsapp_group")
    _, _, publication = queue(channel=channel)
    assert run(dry_run=False).failed == 1
    db_session.refresh(publication)
    assert publication.status == "failed" and publication.last_error.startswith("publisher_refused")


def test_dispatch_checks_product_window_from_actual_send(db_session, cfg, queue, run):
    product = mk_product(db_session)
    channel, _, first = queue(product=product)
    first.created_at = NOW - timedelta(hours=cfg.rules.product_window_hours + 1)
    db_session.flush()
    _, _, second = queue(channel=channel, product=product)
    report = run()
    assert report.sent == 1 and report.failed == 1
    db_session.expire_all()
    assert first.status == "sent"
    assert second.status == "failed" and second.last_error == "product_recently_published"


def test_reaper_releases_stale_queue_even_while_channel_is_paused(
    db_session, session_factory, cfg, queue
):
    channel, _, publication = queue()
    channel.paused = True
    db_session.flush()
    expired_at = NOW + timedelta(minutes=cfg.rules.snapshot_max_age_minutes + 1)
    assert reap(session_factory, cfg=cfg, now=expired_at) == 0
    db_session.refresh(publication)
    assert publication.status == "failed" and publication.last_error == "snapshot_stale"


def test_valid_applied_coupon_appears_with_discount(db_session, shopee, queue, run):
    db_session.add(
        Coupon(
            marketplace_id=shopee.id,
            code="TECH",
            discount_value=Decimal("50"),
            is_public=True,
            data_origin="real",
            valid_until=NOW + timedelta(seconds=1),
        )
    )
    _, _, pub = queue(coupon_code="TECH", coupon_price="650")
    assert run().sent == 1
    db_session.refresh(pub)
    assert "TECH" in pub.message and "650,00" in pub.message


def test_kill_switch_before_send_stops_publisher(db_session, queue, run):
    _, _, pub = queue()
    checks = iter([False, False, True])
    assert run(is_blocked=lambda: next(checks)).skipped["kill_switch"] == 1
    db_session.refresh(pub)
    assert pub.status == "pending" and pub.attempts == 0 and pub.external_message_id is None


def test_global_daily_limit_counts_all_channels(db_session, queue, run, cfg):
    limited = cfg.model_copy(
        update={"rules": cfg.rules.model_copy(update={"global_daily_limit": 1})}
    )
    first, deal, _ = queue()
    first.paused = True
    deal.status = "expired"
    _, _, second = queue(channel=mk_channel(db_session))
    deal.status = "approved"
    first.paused = False
    db_session.flush()
    report = run(config=limited)
    assert report.sent == 1 and report.skipped["global_daily_limit"] == 1
    db_session.refresh(second)
    assert second.status == "pending"


def test_telegram_test_mode_persists_exact_delivered_message(db_session, queue, run, monkeypatch):
    import httpx

    from app.publishing import gateways

    channel = mk_channel(db_session, "telegram_channel")
    channel.external_id = "-1001234"
    _, _, pub = queue(channel=channel)
    monkeypatch.setattr(gateways, "affiliate_link_is_reachable", lambda _url, _hosts: True)
    observed = []

    def handle(request):
        import json

        if request.url.path.endswith("/getChat"):
            return httpx.Response(200, json={"ok": True, "result": {"type": "channel"}})
        observed.append(json.loads(request.content)["text"])
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 73}})

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        registry = build_publisher_registry()
        registry.register(
            "telegram_channel", gateways.TelegramPublisher(client, "111:test", {"-1001234"})
        )
        assert run(publishers=registry, dry_run=False).sent == 1
        assert run(publishers=registry, dry_run=False).sent == 0

    db_session.refresh(pub)
    assert pub.dry_run is False and pub.external_message_id == "73"
    assert observed == [pub.message]
    assert pub.message.startswith("[TESTE]\n")
