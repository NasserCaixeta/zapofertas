"""Normalização RawListing → seller/listing/produto/snapshot (Postgres real)."""

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.catalog.models import Category, Listing, Product, ProductIdentifier, Seller
from app.catalog.normalize import OriginMismatch, UnsupportedCurrency, normalize_listing
from app.connectors.base import RawListing
from app.core.models_base import utcnow
from app.curation.models import Coupon
from app.pricing.final_price import PricingConfig
from app.pricing.models import PriceSnapshot

PRICING = PricingConfig(
    usd_brl=Decimal("5.50"),
    reference_uf="SP",
    icms_rate=Decimal("0.18"),
    ii_threshold_usd=Decimal("50"),
    ii_rate_below=Decimal("0"),
    ii_rate_above=Decimal("0.60"),
    ii_deduction_usd=Decimal("20"),
)


def mk_raw(marketplace: str = "shopee", external_id: str = "111", **kw) -> RawListing:
    fields = {
        "marketplace": marketplace,
        "external_id": external_id,
        "canonical_url": f"https://shopee.com.br/product/1/{external_id}",
        "title": "Placa de Vídeo RTX 4060",
        "image_url": "https://cf.shopee.com.br/file/x.jpg",
        "price": Decimal("1999.90"),
        "list_price": Decimal("2499.90"),
        "available": True,
        "seller_external_id": "shop-1",
        "seller_name": "Loja Um",
        "seller_is_official": True,
        "rating": Decimal("4.80"),
        "rating_count": 10,
        "sold_count": 99,
        "coupon_code": None,
        "identifiers": {},
        "category_hint": "placas-de-video",
        "data_origin": "mock",
        "raw": {"itemId": external_id, "price": Decimal("1999.90")},
    }
    fields.update(kw)
    return RawListing(**fields)


@pytest.fixture
def gpu(db_session) -> Category:
    cat = Category(slug="placas-de-video", name="Placas de vídeo", config={})
    ssd = Category(slug="ssd-armazenamento", name="SSD", config={})
    db_session.add_all([cat, ssd])
    db_session.flush()
    return cat


def _norm(db_session, raw, marketplace, **kw):
    return normalize_listing(
        db_session, raw, marketplace_id=marketplace.id, pricing=PRICING, now=utcnow(), **kw
    )


def _count(db_session, model) -> int:
    return db_session.scalar(select(func.count()).select_from(model))


def test_first_run_creates_listing_seller_snapshot(db_session, shopee, gpu):
    result = _norm(db_session, mk_raw(), shopee)
    assert result.created is True
    listing = db_session.get(Listing, result.listing_id)
    assert listing.external_id == "111" and listing.category_id == gpu.id
    assert listing.seller.name == "Loja Um" and listing.seller.is_official_store is True
    snap = db_session.get(PriceSnapshot, result.snapshot_id)
    assert snap.price == Decimal("1999.90") and snap.list_price == Decimal("2499.90")
    assert snap.final_price == Decimal("1999.90") and snap.estimated_taxes is None
    assert snap.source == "mock" and snap.available is True and snap.currency == "BRL"
    assert snap.rating == Decimal("4.80") and snap.sold_count == 99


def test_second_run_updates_listing_and_appends_snapshot(db_session, shopee, gpu):
    first = normalize_listing(
        db_session,
        mk_raw(),
        marketplace_id=shopee.id,
        pricing=PRICING,
        now=utcnow() - timedelta(hours=1),
    )
    second = _norm(
        db_session, mk_raw(title="RTX 4060 novo título", price=Decimal("1899.00")), shopee
    )
    assert (first.created, second.created) == (True, False)
    assert first.listing_id == second.listing_id
    assert _count(db_session, Listing) == 1 and _count(db_session, Seller) == 1
    assert _count(db_session, PriceSnapshot) == 2
    listing = db_session.get(Listing, first.listing_id)
    db_session.refresh(listing)
    assert listing.title == "RTX 4060 novo título"
    assert listing.last_seen_at > listing.first_seen_at


@pytest.mark.parametrize("origin", ["mock", "real"])
def test_data_origin_propagates_to_all_rows(db_session, shopee, gpu, origin):
    result = _norm(db_session, mk_raw(data_origin=origin), shopee)
    listing = db_session.get(Listing, result.listing_id)
    snap = db_session.get(PriceSnapshot, result.snapshot_id)
    assert listing.data_origin == snap.data_origin == listing.seller.data_origin == origin
    assert snap.source == ("mock" if origin == "mock" else "api")


def test_origin_mismatch_raises_and_keeps_listing(db_session, shopee, gpu):
    first = _norm(db_session, mk_raw(data_origin="mock"), shopee)
    with pytest.raises(OriginMismatch):
        _norm(db_session, mk_raw(data_origin="real", title="outro"), shopee)
    listing = db_session.get(Listing, first.listing_id)
    db_session.refresh(listing)
    assert listing.data_origin == "mock" and listing.title != "outro"
    assert _count(db_session, PriceSnapshot) == 1


def test_requested_category_wins_over_connector_hint(db_session, shopee, gpu):
    # M4: a categoria pedida na descoberta (fallback_category_slug) tem precedência sobre o
    # category_hint do conector quando ambos existem; o hint vale quando não há pedida.
    a = _norm(
        db_session,
        mk_raw(external_id="a", category_hint="nao-existe"),
        shopee,
        fallback_category_slug="ssd-armazenamento",
    )
    b = _norm(db_session, mk_raw(external_id="b", category_hint=None), shopee)
    c = _norm(
        db_session, mk_raw(external_id="c"), shopee, fallback_category_slug="ssd-armazenamento"
    )
    d = _norm(db_session, mk_raw(external_id="d"), shopee)
    e = _norm(db_session, mk_raw(external_id="e"), shopee, fallback_category_slug="nao-existe")
    assert db_session.get(Listing, a.listing_id).category.slug == "ssd-armazenamento"
    assert db_session.get(Listing, b.listing_id).category_id is None
    assert db_session.get(Listing, c.listing_id).category.slug == "ssd-armazenamento"
    assert db_session.get(Listing, d.listing_id).category.slug == "placas-de-video"
    assert db_session.get(Listing, e.listing_id).category.slug == "placas-de-video"


def test_same_gtin_from_two_marketplaces_shares_product(db_session, shopee, aliexpress, gpu):
    a = _norm(
        db_session, mk_raw(identifiers={"ean": "7891234567895", "asin": "B0CMOCK001"}), shopee
    )
    b = _norm(
        db_session,
        mk_raw("aliexpress", "222", identifiers={"gtin": "07891234567895"}),
        aliexpress,
    )
    assert a.product_id is not None and a.product_id == b.product_id
    product = db_session.get(Product, a.product_id)
    assert product.category_id == gpu.id and product.canonical_name.startswith("Placa")
    ids = {(i.type, i.value) for i in product.identifiers}
    assert ids == {("gtin", "07891234567895"), ("asin", "B0CMOCK001")}
    assert db_session.get(Listing, b.listing_id).product_id == a.product_id


def test_new_identifier_is_added_to_matched_product(db_session, shopee, aliexpress, gpu):
    a = _norm(db_session, mk_raw(identifiers={"ean": "7891234567895"}), shopee)
    _norm(
        db_session,
        mk_raw("aliexpress", "222", identifiers={"ean": "7891234567895", "asin": "B0CMOCK002"}),
        aliexpress,
    )
    assert _count(db_session, Product) == 1
    assert (
        db_session.scalar(
            select(ProductIdentifier.product_id).where(ProductIdentifier.value == "B0CMOCK002")
        )
        == a.product_id
    )


def test_no_strong_identifier_no_product(db_session, shopee, gpu):
    r = _norm(db_session, mk_raw(identifiers={"shopee_item": "111", "ean": "123"}), shopee)
    assert r.product_id is None and _count(db_session, Product) == 0


def _coupon(db_session, marketplace, **kw) -> Coupon:
    fields = {
        "marketplace_id": marketplace.id,
        "code": "TECH10",
        "discount_value": Decimal("100.00"),
        "is_public": True,
        "data_origin": "mock",
    }
    fields.update(kw)
    coupon = Coupon(**fields)
    db_session.add(coupon)
    db_session.flush()
    return coupon


def test_public_valid_coupon_sets_price_with_coupon_and_final(db_session, shopee, gpu):
    now = utcnow()
    _coupon(
        db_session, shopee, valid_from=now - timedelta(days=1), valid_until=now + timedelta(days=1)
    )
    r = _norm(db_session, mk_raw(coupon_code="TECH10"), shopee)
    snap = db_session.get(PriceSnapshot, r.snapshot_id)
    assert snap.price_with_coupon == Decimal("1899.90") and snap.final_price == Decimal("1899.90")


def test_normalize_records_applied_coupon_code(db_session, shopee, gpu):
    _coupon(db_session, shopee)
    r = _norm(db_session, mk_raw(coupon_code="TECH10"), shopee)
    assert db_session.get(PriceSnapshot, r.snapshot_id).coupon_code == "TECH10"


def test_normalize_no_coupon_code_when_not_applied(db_session, shopee, gpu):
    _coupon(db_session, shopee, is_public=False)
    r = _norm(db_session, mk_raw(coupon_code="TECH10"), shopee)
    snap = db_session.get(PriceSnapshot, r.snapshot_id)
    assert snap.price_with_coupon is None and snap.coupon_code is None


def test_conditions_persisted(db_session, shopee, gpu):
    r = _norm(db_session, mk_raw(conditions=("app_only", "pix")), shopee)
    assert db_session.get(PriceSnapshot, r.snapshot_id).conditions == ["app_only", "pix"]
    r2 = _norm(db_session, mk_raw(external_id="222"), shopee)
    assert db_session.get(PriceSnapshot, r2.snapshot_id).conditions == []


def test_percent_coupon_respects_min_order(db_session, shopee, gpu):
    _coupon(
        db_session,
        shopee,
        discount_value=None,
        discount_pct=Decimal("10"),
        min_order=Decimal("3000.00"),
    )
    r = _norm(db_session, mk_raw(coupon_code="TECH10"), shopee)
    assert db_session.get(PriceSnapshot, r.snapshot_id).price_with_coupon is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"is_public": False},
        {"valid_until": utcnow() - timedelta(minutes=1)},
        {"valid_from": utcnow() + timedelta(days=1)},
        {"code": "OUTRO"},
        {"data_origin": "real"},  # cupom real não vale para item mock
    ],
)
def test_expired_private_or_other_coupon_ignored(db_session, shopee, gpu, overrides):
    _coupon(db_session, shopee, **overrides)
    r = _norm(db_session, mk_raw(coupon_code="TECH10"), shopee)
    snap = db_session.get(PriceSnapshot, r.snapshot_id)
    assert snap.price_with_coupon is None and snap.final_price == Decimal("1999.90")


def test_international_listing_has_estimated_taxes(db_session, aliexpress, gpu):
    raw = mk_raw("aliexpress", "333", price=Decimal("200.00"), list_price=None, international=True)
    snap = db_session.get(PriceSnapshot, _norm(db_session, raw, aliexpress).snapshot_id)
    assert snap.estimated_taxes == Decimal("43.90") and snap.final_price == Decimal("243.90")


def test_shipping_cost_is_added(db_session, shopee, gpu):
    raw = mk_raw(shipping_cost=Decimal("25.10"))
    snap = db_session.get(PriceSnapshot, _norm(db_session, raw, shopee).snapshot_id)
    assert snap.shipping_cost == Decimal("25.10") and snap.final_price == Decimal("2025.00")


def test_usd_converted_to_brl(db_session, aliexpress, gpu):
    raw = mk_raw(
        "aliexpress", "444", currency="USD", price=Decimal("10.00"), list_price=Decimal("20.00")
    )
    snap = db_session.get(PriceSnapshot, _norm(db_session, raw, aliexpress).snapshot_id)
    assert snap.currency == "BRL" and snap.price == Decimal("55.00")
    assert snap.list_price == Decimal("110.00")


def test_unknown_currency_rejected(db_session, aliexpress, gpu):
    with pytest.raises(UnsupportedCurrency):
        _norm(db_session, mk_raw("aliexpress", "555", currency="EUR"), aliexpress)
    assert _count(db_session, PriceSnapshot) == 0


def test_raw_payload_stored_without_float(db_session, shopee, gpu):
    snap = db_session.get(PriceSnapshot, _norm(db_session, mk_raw(), shopee).snapshot_id)
    assert snap.raw == {"itemId": "111", "price": "1999.90"}


def test_seller_absent_gives_null_seller(db_session, shopee, gpu):
    r = _norm(db_session, mk_raw(seller_external_id=None, seller_name=None), shopee)
    assert db_session.get(Listing, r.listing_id).seller_id is None


def test_update_without_seller_keeps_existing_seller(db_session, shopee, gpu):
    first = _norm(db_session, mk_raw(), shopee)
    _norm(db_session, mk_raw(seller_external_id=None, seller_name=None), shopee)
    listing = db_session.get(Listing, first.listing_id)
    db_session.refresh(listing)
    assert listing.seller_id is not None


def test_usd_item_at_threshold_is_exempt_with_odd_rate(db_session, aliexpress, gpu):
    from dataclasses import replace

    odd = replace(PRICING, usd_brl=Decimal("5.4321"))
    raw = mk_raw(
        "aliexpress",
        "usd50",
        currency="USD",
        price=Decimal("50.00"),
        list_price=None,
        international=True,
    )
    r = normalize_listing(db_session, raw, marketplace_id=aliexpress.id, pricing=odd, now=utcnow())
    snap = db_session.get(PriceSnapshot, r.snapshot_id)
    assert snap.price == Decimal("271.61")
    assert snap.estimated_taxes == Decimal("59.62")  # só ICMS: 271,61 × 0,18 / 0,82
