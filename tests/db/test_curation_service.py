"""evaluate_snapshot contra Postgres real: decisão, idempotência e breakdown."""

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select, text

from app.catalog.models import Product
from app.curation.config import load_scoring_config
from app.curation.models import Coupon, Deal, DealScore
from app.curation.service import SnapshotNotFound, evaluate_snapshot, load_facts
from tests.db.curation_helpers import (
    NOW,
    mk_category,
    mk_history,
    mk_listing,
    mk_snapshot,
)

CFG = load_scoring_config()


def evaluate(db_session, snapshot, *, now=NOW, app_env="production"):
    return evaluate_snapshot(db_session, snapshot.id, config=CFG, now=now, app_env=app_env)


@pytest.fixture
def gpu(db_session):
    return mk_category(db_session)


def test_rich_history_drop_is_approved(db_session, shopee, gpu):
    listing = mk_listing(db_session, shopee, gpu)
    mk_history(db_session, listing)
    snap = mk_snapshot(db_session, listing, "700.00")

    decision = evaluate(db_session, snap)

    assert decision.status == "approved", decision
    assert decision.score >= 80 and decision.confidence >= Decimal("0.70")
    assert decision.reasons == () and decision.scoring_version == CFG.version
    deal = db_session.scalar(select(Deal).where(Deal.snapshot_id == snap.id))
    assert deal.status == "approved" and deal.rejection_reasons == []
    assert deal.score == decision.score and deal.confidence == decision.confidence
    assert deal.scoring_version == CFG.version and deal.evaluated_at == NOW
    assert deal.data_origin == "real" and deal.listing_id == listing.id
    breakdown = db_session.get(DealScore, deal.id)
    assert breakdown.total == deal.score
    assert breakdown.components["score"]["discount_vs_median"] == "1.0000"
    assert breakdown.components["score"]["historical_low"] == "1.0000"
    assert set(breakdown.components["confidence"]) >= {"history_days", "completeness"}
    assert breakdown.components["inputs"]["median_30d"] == "1000.00"
    assert breakdown.components["inputs"]["history_snapshots"] == 12
    assert breakdown.weights["score"]["discount_vs_median"] == 30
    assert breakdown.weights["confidence"]["history_days"] == "0.30"


def test_absurd_price_is_rejected_even_with_great_score(db_session, shopee, gpu):
    listing = mk_listing(db_session, shopee, gpu)
    mk_history(db_session, listing)
    snap = mk_snapshot(db_session, listing, "5.00")

    decision = evaluate(db_session, snap)

    assert decision.status == "rejected"
    assert decision.reasons == ("below_sane_price",)
    assert decision.score >= 80  # o score é gravado para calibração, mas não salva o deal


def test_no_history_never_approved(db_session, shopee, gpu):
    listing = mk_listing(db_session, shopee, gpu)
    snap = mk_snapshot(db_session, listing, "700.00")

    decision = evaluate(db_session, snap)

    assert decision.status == "review"
    assert "low_confidence" in decision.reasons
    assert "insufficient_history" in decision.reasons
    assert decision.confidence < Decimal("0.70")


def test_evaluate_twice_is_idempotent(db_session, shopee, gpu):
    listing = mk_listing(db_session, shopee, gpu)
    mk_history(db_session, listing)
    snap = mk_snapshot(db_session, listing, "700.00")

    first = evaluate(db_session, snap)
    second = evaluate(db_session, snap)

    assert first == second
    assert db_session.scalar(select(func.count()).select_from(Deal)) == 1
    assert db_session.scalar(select(func.count()).select_from(DealScore)) == 1


@pytest.mark.parametrize("terminal", ["published", "expired"])
def test_terminal_deal_not_reevaluated(db_session, shopee, gpu, terminal):
    listing = mk_listing(db_session, shopee, gpu)
    snap = mk_snapshot(db_session, listing, "700.00")
    evaluate(db_session, snap)
    db_session.execute(text("UPDATE deal SET status = :s"), {"s": terminal})
    db_session.expire_all()

    again = evaluate(db_session, snap, now=NOW + timedelta(minutes=5))

    assert again.status == terminal and again.reevaluated is False
    deal = db_session.scalar(select(Deal))
    assert deal.status == terminal and deal.evaluated_at == NOW


def test_history_excludes_evaluated_snapshot(db_session, shopee, gpu):
    listing = mk_listing(db_session, shopee, gpu)
    snap = mk_snapshot(db_session, listing, "700.00")
    mk_snapshot(db_session, listing, "650.00", at=NOW + timedelta(minutes=1))  # posterior

    facts, _rules = load_facts(db_session, snap.id, config=CFG, now=NOW)

    assert facts.history.snapshot_count == 0 and facts.history.min_price is None


def test_peers_from_same_product(db_session, shopee, aliexpress, gpu):
    product = Product(canonical_name="RTX")
    db_session.add(product)
    db_session.flush()
    mine = mk_listing(db_session, shopee, gpu, "A", product=product)
    other = mk_listing(db_session, aliexpress, gpu, "B", product=product)
    stale = mk_listing(db_session, aliexpress, gpu, "C", product=product)
    mk_snapshot(db_session, other, "800.00", at=NOW - timedelta(hours=2))
    mk_snapshot(db_session, other, "900.00", at=NOW - timedelta(hours=1))  # o mais recente
    mk_snapshot(db_session, stale, "100.00", at=NOW - timedelta(hours=49))  # fora da janela
    mk_snapshot(db_session, other, "1.00", at=NOW + timedelta(hours=1))  # posterior: ignora
    snap = mk_snapshot(db_session, mine, "850.00")

    facts, _ = load_facts(db_session, snap.id, config=CFG, now=NOW)

    assert facts.product_id == product.id
    assert facts.peer_prices == (Decimal("900.00"),)


def test_unavailable_peer_ignored(db_session, shopee, aliexpress, gpu):
    product = Product(canonical_name="RTX")
    db_session.add(product)
    db_session.flush()
    mine = mk_listing(db_session, shopee, gpu, "A", product=product)
    other = mk_listing(db_session, aliexpress, gpu, "B", product=product)
    mk_snapshot(db_session, other, "800.00", at=NOW - timedelta(hours=2))
    mk_snapshot(db_session, other, "900.00", at=NOW - timedelta(hours=1), available=False)
    snap = mk_snapshot(db_session, mine, "850.00")

    facts, _ = load_facts(db_session, snap.id, config=CFG, now=NOW)

    assert facts.peer_prices == ()


def test_coupon_expired_gate(db_session, shopee, gpu):
    listing = mk_listing(db_session, shopee, gpu)
    coupon = Coupon(
        marketplace_id=shopee.id,
        listing_id=listing.id,
        code="OFF100",
        discount_value=Decimal("100.00"),
        valid_until=NOW + timedelta(minutes=30),
        is_public=True,
        data_origin="real",
    )
    db_session.add(coupon)
    snap = mk_snapshot(db_session, listing, "1000.00", coupon_price="900.00")

    valid = evaluate(db_session, snap)
    assert "coupon_expired" not in valid.reasons

    expired = evaluate(db_session, snap, now=NOW + timedelta(minutes=31))
    assert expired.status == "rejected" and "coupon_expired" in expired.reasons


def test_international_unknown_shipping_rejected(db_session, aliexpress, gpu):
    listing = mk_listing(db_session, aliexpress, gpu)
    snap = mk_snapshot(db_session, listing, "1000.00", shipping=None, taxes="219.51")

    decision = evaluate(db_session, snap)

    assert decision.status == "rejected"
    assert decision.reasons == ("shipping_unknown_international",)


def test_domestic_unknown_shipping_not_rejected(db_session, shopee, gpu):
    listing = mk_listing(db_session, shopee, gpu)
    snap = mk_snapshot(db_session, listing, "1000.00", shipping=None)

    assert evaluate(db_session, snap).status == "review"


def test_mock_in_production_rejected(db_session, shopee, gpu):
    listing = mk_listing(db_session, shopee, gpu, data_origin="mock")
    snap = mk_snapshot(db_session, listing, "1000.00")

    assert "mock_in_production" in evaluate(db_session, snap, app_env="production").reasons
    assert "mock_in_production" not in evaluate(db_session, snap, app_env="local").reasons


def test_listing_without_category_rejected(db_session, shopee):
    listing = mk_listing(db_session, shopee, None)
    snap = mk_snapshot(db_session, listing, "1000.00")

    assert "out_of_scope_category" in evaluate(db_session, snap).reasons


def test_missing_snapshot_raises(db_session):
    with pytest.raises(SnapshotNotFound):
        evaluate_snapshot(db_session, 999_999, config=CFG, now=NOW, app_env="local")


def test_views_count_by_status_and_reason(db_session, shopee, gpu):
    ok = mk_listing(db_session, shopee, gpu, "OK")
    mk_history(db_session, ok)
    evaluate(db_session, mk_snapshot(db_session, ok, "700.00"))
    acc = mk_listing(db_session, shopee, gpu, "ACC", title="Suporte para placa de vídeo")
    evaluate(db_session, mk_snapshot(db_session, acc, "50.00"))
    gone = mk_listing(db_session, shopee, gpu, "GONE")
    evaluate(db_session, mk_snapshot(db_session, gone, "1000.00", available=False))

    rows = db_session.execute(
        text(
            "SELECT marketplace, status, deals FROM deal_decision_daily "
            "WHERE day = (:now AT TIME ZONE 'UTC')::date ORDER BY status"
        ),
        {"now": NOW},
    ).all()
    assert [tuple(r) for r in rows] == [("shopee", "approved", 1), ("shopee", "rejected", 2)]

    reasons = dict(
        db_session.execute(
            text("SELECT reason, deals FROM deal_reason_daily WHERE status = 'rejected'")
        ).all()
    )
    assert reasons == {"accessory": 1, "below_sane_price": 1, "unavailable": 1}
