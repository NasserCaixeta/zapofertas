"""Correções pós-revisão da fase 4: cenários que davam `approved` indevidamente."""

from datetime import timedelta
from decimal import Decimal

import pytest

from app.catalog.models import Product
from app.curation.config import load_scoring_config
from app.curation.service import evaluate_snapshot
from tests.db.curation_helpers import NOW, mk_category, mk_history, mk_listing, mk_snapshot

CFG = load_scoring_config()


def evaluate(db_session, snapshot, *, now=NOW, app_env="production", config=CFG):
    return evaluate_snapshot(db_session, snapshot.id, config=config, now=now, app_env=app_env)


@pytest.fixture
def gpu(db_session):
    return mk_category(db_session)


def with_peers(db_session, marketplace, category, listing, prices, *, data_origin="real"):
    """Põe `listing` num produto com outros listings cotados a `prices` há 1 h."""
    product = Product(canonical_name="produto")
    db_session.add(product)
    db_session.flush()
    listing.product_id = product.id
    for i, price in enumerate(prices):
        peer = mk_listing(
            db_session, marketplace, category, f"PEER{i}", product=product, data_origin=data_origin
        )
        mk_snapshot(db_session, peer, price, at=NOW - timedelta(hours=1))
    db_session.flush()
    return product


# --- C1: desconto suspeito (preço errado com histórico bom) --------------------


def test_c1_ninety_percent_drop_is_not_approved(db_session, shopee, gpu):
    listing = mk_listing(db_session, shopee, gpu, title="Placa de Vídeo RTX 4090 24GB")
    mk_history(db_session, listing, "12000.00")
    snap = mk_snapshot(db_session, listing, "1200.00")

    decision = evaluate(db_session, snap)

    assert decision.status == "review"
    assert "suspicious_discount" in decision.reasons


def test_c1_far_below_peers_is_not_approved(db_session, shopee, gpu):
    listing = mk_listing(db_session, shopee, gpu)
    mk_history(db_session, listing, "1000.00")
    with_peers(db_session, shopee, gpu, listing, ["2000.00", "2100.00"])
    snap = mk_snapshot(db_session, listing, "700.00")  # 30% de desconto, mas < 0.40 × 2050

    decision = evaluate(db_session, snap)

    assert decision.status == "review"
    assert "suspicious_discount" in decision.reasons


def test_c1_category_override_of_max_discount(db_session, shopee):
    cat = mk_category(db_session, scoring={"max_auto_discount_pct": "0.20"})
    listing = mk_listing(db_session, shopee, cat)
    mk_history(db_session, listing, "1000.00")
    snap = mk_snapshot(db_session, listing, "700.00")

    assert "suspicious_discount" in evaluate(db_session, snap).reasons


def test_c1_normal_drop_still_approved(db_session, shopee, gpu):
    listing = mk_listing(db_session, shopee, gpu)
    mk_history(db_session, listing, "1000.00")
    snap = mk_snapshot(db_session, listing, "700.00")

    assert evaluate(db_session, snap).status == "approved"


# --- I1: mais caro que a mediana dos pares ------------------------------------


def test_i1_above_peer_median_is_not_approved(db_session, shopee, gpu):
    listing = mk_listing(db_session, shopee, gpu)
    mk_history(db_session, listing, "2000.00")
    with_peers(db_session, shopee, gpu, listing, ["900.00", "900.00", "900.00"])
    snap = mk_snapshot(db_session, listing, "1000.00")

    decision = evaluate(db_session, snap)

    assert decision.status == "review"
    assert "above_peer_median" in decision.reasons


def test_i1_at_or_below_peer_median_can_be_approved(db_session, shopee, gpu):
    listing = mk_listing(db_session, shopee, gpu)
    mk_history(db_session, listing, "1000.00")
    with_peers(db_session, shopee, gpu, listing, ["700.00", "800.00"])
    snap = mk_snapshot(db_session, listing, "700.00")

    decision = evaluate(db_session, snap)

    assert decision.status == "approved", decision
    assert decision.confidence == Decimal("1.00")


# --- C2: histórico de poucas horas -------------------------------------------


def test_c2_hours_of_history_is_not_approved(db_session, shopee, gpu):
    listing = mk_listing(db_session, shopee, gpu)
    for i in range(10):  # a cada 30 min nas últimas ~5 h: history_days = 0
        mk_snapshot(db_session, listing, "5000.00", at=NOW - timedelta(minutes=30 * (10 - i)))
    with_peers(db_session, shopee, gpu, listing, ["3600.00"])
    snap = mk_snapshot(db_session, listing, "3500.00")

    decision = evaluate(db_session, snap)

    assert decision.status == "review"
    assert "insufficient_history_days" in decision.reasons
    assert decision.confidence < Decimal("0.70")


# --- M1: vendedor desconhecido -------------------------------------------------


def test_m1_unknown_seller_is_not_approved(db_session, shopee, gpu):
    listing = mk_listing(db_session, shopee, gpu, official=None)
    mk_history(db_session, listing, "1000.00")
    snap = mk_snapshot(db_session, listing, "700.00")

    decision = evaluate(db_session, snap)

    assert decision.status == "review"
    assert "unknown_seller" in decision.reasons


# --- I3: categoria sem piso de sanidade ----------------------------------------


def test_i3_category_without_sane_price_is_not_approved(db_session, shopee):
    from app.catalog.models import Category

    cat = Category(slug="sem-piso", name="Sem piso", config={})
    db_session.add(cat)
    db_session.flush()
    listing = mk_listing(db_session, shopee, cat)
    mk_history(db_session, listing, "1000.00")
    snap = mk_snapshot(db_session, listing, "700.00")

    decision = evaluate(db_session, snap)

    assert decision.status == "review"
    assert "missing_sane_price" in decision.reasons


# --- M2: mutantes sobreviventes -------------------------------------------------


def _coupon(db_session, marketplace, listing, *, is_public=True, data_origin="real"):
    from app.curation.models import Coupon

    db_session.add(
        Coupon(
            marketplace_id=marketplace.id,
            listing_id=listing.id,
            code="OFF100",
            discount_value=Decimal("100.00"),
            is_public=is_public,
            data_origin=data_origin,
        )
    )
    db_session.flush()


def test_m2_public_coupon_of_same_origin_validates(db_session, shopee, gpu):
    listing = mk_listing(db_session, shopee, gpu)
    _coupon(db_session, shopee, listing)
    snap = mk_snapshot(db_session, listing, "1000.00", coupon_price="900.00")

    assert "coupon_expired" not in evaluate(db_session, snap).reasons


def test_m2_non_public_coupon_does_not_validate_price(db_session, shopee, gpu):
    listing = mk_listing(db_session, shopee, gpu)
    _coupon(db_session, shopee, listing, is_public=False)
    snap = mk_snapshot(db_session, listing, "1000.00", coupon_price="900.00")

    assert "coupon_expired" in evaluate(db_session, snap).reasons


def test_m2_coupon_of_other_origin_does_not_validate_price(db_session, shopee, gpu):
    listing = mk_listing(db_session, shopee, gpu)
    _coupon(db_session, shopee, listing, data_origin="mock")
    snap = mk_snapshot(db_session, listing, "1000.00", coupon_price="900.00")

    assert "coupon_expired" in evaluate(db_session, snap).reasons


def test_m2_peers_must_share_data_origin(db_session, shopee, gpu):
    from app.curation.service import load_facts

    listing = mk_listing(db_session, shopee, gpu)
    with_peers(db_session, shopee, gpu, listing, ["900.00"], data_origin="mock")
    snap = mk_snapshot(db_session, listing, "1000.00")

    facts, _ = load_facts(db_session, snap.id, config=CFG, now=NOW)

    assert facts.product_id is not None and facts.peer_prices == ()
