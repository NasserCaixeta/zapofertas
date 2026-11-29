"""Enfileiramento (outbox): idempotência, dedup, anti-spam, links e salvaguardas."""

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.affiliate.models import AffiliateLink
from app.connectors.mock import MercadoLivreMock, ShopeeMock
from app.curation.models import Deal
from app.publishing.config import load_publishing_config
from app.publishing.models import Publication
from app.publishing.outbox import enqueue
from app.publishing.rules import idempotency_key
from tests.db.conftest import mk_marketplace
from tests.db.publishing_helpers import (
    NOW,
    FakeShopee,
    mk_channel,
    mk_deal,
    mk_product,
    new_snapshot,
)

CFG = load_publishing_config()


@pytest.fixture
def run(session_factory, db_session):
    def _run(registry=None, *, blocked=False, now=NOW, plan=False):
        report = enqueue(
            session_factory,
            registry=registry if registry is not None else {"shopee": FakeShopee()},
            cfg=CFG,
            blocked=blocked,
            now=now,
            plan=plan,
        )
        db_session.expire_all()
        return report

    return _run


def _pubs(db_session):
    return db_session.scalars(select(Publication).order_by(Publication.id)).all()


def test_enqueue_creates_one_per_channel(db_session, shopee, run):
    deal = mk_deal(db_session, shopee)
    c1, c2 = mk_channel(db_session), mk_channel(db_session, "whatsapp_group")
    report = run()
    assert report.created == 2, report
    pubs = _pubs(db_session)
    assert {p.channel_id for p in pubs} == {c1.id, c2.id}
    p = pubs[0]
    assert p.status == "pending" and p.deal_id == deal.id and p.listing_id == deal.listing_id
    assert p.final_price == Decimal("700.00") and p.price_bucket == "700" and p.coupon_code is None
    assert p.idempotency_key == idempotency_key(p.channel_id, deal.listing_id, "700", None)
    assert p.scheduled_at == NOW and p.attempts == 0
    link = db_session.get(AffiliateLink, p.affiliate_link_id)
    assert link.status == "valid" and link.channel_id == p.channel_id
    assert link.sub_ids == [f"ch{p.channel_id}", "zapofertas", str(deal.id)]
    assert db_session.get(Deal, deal.id).status == "approved"


def test_enqueue_twice_is_idempotent(db_session, shopee, run):
    mk_deal(db_session, shopee)
    mk_channel(db_session)
    connector = FakeShopee()
    assert run({"shopee": connector}).created == 1
    report = run({"shopee": connector})
    assert report.created == 0 and report.skipped["already_enqueued"] == 1
    assert len(_pubs(db_session)) == 1
    assert connector.calls == 1  # não gera link de novo
    assert db_session.scalar(select(func.count()).select_from(AffiliateLink)) == 1


def test_mock_deal_skips_real_channel(db_session, shopee, run):
    mk_deal(db_session, shopee, origin="mock")
    dry = mk_channel(db_session)
    mk_channel(db_session, "whatsapp_group")
    report = run({"shopee": ShopeeMock()})
    assert report.created == 1 and report.skipped["mock_on_real_channel"] == 1
    assert [p.channel_id for p in _pubs(db_session)] == [dry.id]
    link = db_session.scalar(select(AffiliateLink))
    assert link.url.startswith("https://mock.zapofertas.invalid/") and link.generated_by == "mock"


def test_paused_unauthorized_and_bad_hours_channels_skipped(db_session, shopee, run):
    mk_deal(db_session, shopee)
    mk_channel(db_session, paused=True)
    mk_channel(db_session, "whatsapp_group", authorized=False)
    mk_channel(db_session, active_hours={"start": "08:00", "end": "08:00"})
    report = run()
    assert report.created == 0
    assert report.skipped["channel_paused"] == 1
    assert report.skipped["channel_unauthorized"] == 1
    assert report.skipped["invalid_active_hours"] == 1


def test_outside_active_hours_not_enqueued(db_session, shopee, run):
    mk_deal(db_session, shopee)
    # janela de 1 minuto que já passou hoje, no fuso UTC
    t = (NOW - timedelta(hours=2)).strftime("%H:%M")
    t2 = (NOW - timedelta(hours=2) + timedelta(minutes=1)).strftime("%H:%M")
    mk_channel(db_session, active_hours={"start": t, "end": t2, "tz": "UTC"})
    report = run()
    assert report.created == 0 and report.skipped["outside_active_hours"] == 1


def _send(db_session, pub, at):
    pub.status, pub.sent_at = "sent", at
    db_session.flush()


def test_republish_rules(db_session, shopee, run):
    channel = mk_channel(db_session)
    first = mk_deal(db_session, shopee, price="1000.00")
    assert run().created == 1
    _send(db_session, _pubs(db_session)[0], NOW)
    db_session.get(Deal, first.id).status = "published"
    db_session.flush()

    # 2 h depois, queda de 2%: bloqueado
    later = NOW + timedelta(hours=2)
    d2 = mk_deal(db_session, shopee, price="980.00", listing=first.listing, at=later)
    report = run(now=later)
    assert report.created == 0 and report.skipped["republish_too_soon"] == 1

    # queda de 5%: liberado
    db_session.get(Deal, d2.id).status = "expired"
    d3 = mk_deal(
        db_session, shopee, price="950.00", listing=first.listing, at=later + timedelta(minutes=1)
    )
    assert run(now=later + timedelta(minutes=1)).created == 1
    _send(db_session, _pubs(db_session)[-1], later)
    db_session.get(Deal, d3.id).status = "published"

    # mesmo preço com cupom novo: liberado
    t = later + timedelta(minutes=2)
    mk_deal(
        db_session,
        shopee,
        price="950.00",
        listing=first.listing,
        at=t,
        coupon_code="NOVO10",
        coupon_price="950.00",
    )
    assert run(now=t).created == 1
    assert {p.channel_id for p in _pubs(db_session)} == {channel.id}


def test_republish_after_min_hours(db_session, shopee, run):
    mk_channel(db_session)
    first = mk_deal(db_session, shopee, price="1000.00")
    run()
    _send(db_session, _pubs(db_session)[0], NOW)
    db_session.get(Deal, first.id).status = "published"
    t = NOW + timedelta(hours=25)
    mk_deal(db_session, shopee, price="1000.00", listing=first.listing, at=t)
    report = run(now=t)
    # mesmo bucket e sem cupom → mesma chave: a idempotência vence (não republica idêntico)
    assert report.created == 0 and report.skipped["already_enqueued"] == 1
    mk_deal(db_session, shopee, price="1100.00", listing=first.listing, at=t + timedelta(minutes=1))
    assert run(now=t + timedelta(minutes=1)).created == 1


def test_pending_publication_blocks_same_listing(db_session, shopee, run):
    mk_channel(db_session)
    first = mk_deal(db_session, shopee, price="1000.00")
    run()
    db_session.get(Deal, first.id).status = "expired"
    mk_deal(
        db_session, shopee, price="800.00", listing=first.listing, at=NOW + timedelta(minutes=5)
    )
    report = run(now=NOW + timedelta(minutes=5))
    assert report.created == 0 and report.skipped["listing_already_queued"] == 1


def test_product_window_blocks_second_listing(db_session, shopee, run):
    product = mk_product(db_session)
    mk_channel(db_session)
    a = mk_deal(db_session, shopee, product=product, score=90)
    b = mk_deal(db_session, shopee, product=product, score=85)
    report = run()
    assert report.created == 1 and report.skipped["product_recently_published"] == 1
    assert [p.deal_id for p in _pubs(db_session)] == [a.id]  # maior score primeiro
    # fora da janela (12 h) o outro listing pode sair
    t = NOW + timedelta(hours=13)
    mk_deal(db_session, shopee, product=product, listing=b.listing, at=t)
    db_session.get(Deal, b.id).status = "expired"
    assert run(now=t).created == 1


def test_daily_limit_blocks_enqueue(db_session, shopee, run):
    mk_channel(db_session, daily_limit=2)
    for _ in range(3):
        mk_deal(db_session, shopee)
    report = run()
    assert report.created == 2 and report.skipped["daily_limit"] == 1


def test_unsupported_marketplace_expires_deal(db_session, run):
    ml = mk_marketplace("mercadolivre")
    db_session.add(ml)
    db_session.flush()
    deal = mk_deal(db_session, ml, origin="mock")
    mk_channel(db_session)
    report = run({"mercadolivre": MercadoLivreMock()})
    assert report.created == 0 and report.expired_deals == 1
    d = db_session.get(Deal, deal.id)
    assert d.status == "expired" and "affiliate_unsupported" in d.rejection_reasons
    # marketplace fora do registry também
    deal2 = mk_deal(db_session, ml, origin="mock")
    run({})
    assert db_session.get(Deal, deal2.id).status == "expired"


def test_invalid_link_blocks_and_is_recorded_once(db_session, shopee, run):
    mk_deal(db_session, shopee)
    mk_channel(db_session)
    bad = FakeShopee(url="https://phishing.example/x")
    report = run({"shopee": bad})
    assert report.created == 0 and report.skipped["affiliate_link_invalid"] == 1
    report = run({"shopee": bad})
    assert report.skipped["affiliate_link_invalid"] == 1 and bad.calls == 1
    links = db_session.scalars(select(AffiliateLink)).all()
    assert [link.status for link in links] == ["invalid"]
    assert _pubs(db_session) == []


def test_link_failure_is_retried_next_run(db_session, shopee, run):
    mk_deal(db_session, shopee)
    mk_channel(db_session)
    report = run({"shopee": FakeShopee(fail=True)})
    assert report.created == 0 and report.skipped["affiliate_link_failed"] == 1
    assert db_session.scalar(select(func.count()).select_from(AffiliateLink)) == 0
    assert run().created == 1


def test_superseded_or_review_deal_not_enqueued(db_session, shopee, run):
    mk_channel(db_session)
    mk_deal(db_session, shopee, status="review")
    mk_deal(db_session, shopee, status="expired")
    stale_latest = mk_deal(db_session, shopee)
    new_snapshot(db_session, stale_latest.listing, "650.00", at=NOW + timedelta(seconds=1))
    report = run(now=NOW + timedelta(seconds=1))
    assert report.created == 0 and report.skipped["deal_superseded"] == 1


def test_stale_approved_not_enqueued(db_session, shopee, run):
    mk_channel(db_session)
    mk_deal(db_session, shopee, at=NOW - timedelta(minutes=61))
    assert run().created == 0


def test_kill_switch_blocks_enqueue(db_session, shopee, run):
    mk_deal(db_session, shopee)
    mk_channel(db_session)
    report = run(blocked=True)
    assert report.created == 0 and report.skipped["kill_switch"] == 1
    assert _pubs(db_session) == []


def test_plan_mode_writes_nothing(db_session, shopee, run):
    deal = mk_deal(db_session, shopee)
    channel = mk_channel(db_session)
    report = run(plan=True)
    assert report.created == 0 and len(report.planned) == 1
    planned = report.planned[0]
    assert planned.deal_id == deal.id and planned.channel_id == channel.id
    assert planned.affiliate_url.startswith("https://s.shopee.com.br/")
    assert _pubs(db_session) == []
    assert db_session.scalar(select(func.count()).select_from(AffiliateLink)) == 0


def test_error_in_one_deal_does_not_stop_others(db_session, shopee, run, monkeypatch):
    from app.publishing import outbox

    mk_channel(db_session)
    bad = mk_deal(db_session, shopee, score=99)
    good = mk_deal(db_session, shopee, score=80)
    real = outbox._enqueue_deal

    def flaky(session, deal_id, *a, **kw):
        if deal_id == bad.id:
            raise RuntimeError("bug")
        return real(session, deal_id, *a, **kw)

    monkeypatch.setattr(outbox, "_enqueue_deal", flaky)
    report = run()
    assert report.errors == 1 and report.created == 1
    assert [p.deal_id for p in _pubs(db_session)] == [good.id]


def test_plan_respects_product_window_and_daily_limit(db_session, shopee, run):
    product = mk_product(db_session)
    mk_channel(db_session, daily_limit=1)
    winner = mk_deal(db_session, shopee, product=product, score=95)
    mk_deal(db_session, shopee, product=product, score=90)
    mk_deal(db_session, shopee, score=85)

    report = run(plan=True)
    assert [item.deal_id for item in report.planned] == [winner.id]
    assert report.skipped["product_recently_published"] == 1
    assert report.skipped["daily_limit"] == 1
    assert _pubs(db_session) == []


def test_connector_from_other_origin_does_not_generate_link(db_session, shopee, run):
    mk_deal(db_session, shopee, origin="mock")
    mk_channel(db_session)
    real_connector = FakeShopee()

    report = run({"shopee": real_connector})
    assert report.skipped["connector_origin_mismatch"] == 1
    assert real_connector.calls == 0
    assert _pubs(db_session) == []
