from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.connectors.base import (
    AffiliateLinkResult,
    Capability,
    RawListing,
    SubIds,
    UnsupportedCapability,
    require,
)
from app.connectors.real.aliexpress import AliExpressConnector
from app.connectors.real.shopee import ShopeeConnector
from app.connectors.registry import NotImplementedConnector, build_registry


def test_registry_registers_mock_factories_in_local(settings_local, fake_factories):
    reg = build_registry(settings_local, mock_factories=fake_factories)
    assert set(reg) == set(fake_factories) and all(c.data_origin == "mock" for c in reg.values())


def test_registry_production_never_has_mocks(settings_prod_mock_flag_on, fake_factories):
    reg = build_registry(settings_prod_mock_flag_on, mock_factories=fake_factories)
    assert all(c.data_origin != "mock" for c in reg.values())
    assert reg == {}


def test_registry_without_mock_flag_is_empty(base_env, settings_local, fake_factories):
    s = settings_local.model_copy(update={"mock_connectors": False})
    assert build_registry(s, mock_factories=fake_factories) == {}


def test_enabled_real_marketplace_replaces_mock(settings_local_shopee_enabled, fake_factories):
    reg = build_registry(settings_local_shopee_enabled, mock_factories=fake_factories)
    assert isinstance(reg["shopee"], ShopeeConnector)
    assert reg["shopee"].data_origin == "real"
    assert reg["aliexpress"].data_origin == "mock"


def test_production_with_real_enabled_has_only_real(settings_prod_shopee_enabled, fake_factories):
    reg = build_registry(settings_prod_shopee_enabled, mock_factories=fake_factories)
    assert set(reg) == {"shopee"} and reg["shopee"].data_origin == "real"


def test_registry_rejects_factory_with_wrong_marketplace(settings_local, fake_factories):
    bad = {"shopee": fake_factories["aliexpress"]}
    with pytest.raises(ValueError, match="shopee"):
        build_registry(settings_local, mock_factories=bad)


def test_not_implemented_connector_raises_everywhere(gpu_category):
    c = NotImplementedConnector("shopee")
    assert c.data_origin == "real" and c.capabilities == frozenset()
    with pytest.raises(UnsupportedCapability):
        c.discover(gpu_category, limit=1)
    with pytest.raises(UnsupportedCapability):
        c.get_item("1")
    with pytest.raises(UnsupportedCapability):
        c.make_affiliate_link("https://shopee.com.br/x", SubIds(channel="wa1"))


def test_require_raises_for_undeclared_capability():
    c = NotImplementedConnector("aliexpress")
    with pytest.raises(UnsupportedCapability, match="affiliate_link"):
        require(c, Capability.AFFILIATE_LINK)


def test_require_passes_for_declared_capability(fake_factories):
    c = fake_factories["shopee"]()
    c.capabilities = frozenset({Capability.SEARCH})
    require(c, Capability.SEARCH)


def test_capability_values_are_lowercase_names():
    assert {c.value for c in Capability} == {
        "discover_deals",
        "search",
        "get_item",
        "price",
        "availability",
        "coupons",
        "affiliate_link",
    }


def test_sub_ids_as_list_fixed_order_without_none():
    assert SubIds(channel="wa1").as_list() == ["wa1"]
    assert SubIds(channel="wa1", campaign="bf", deal_id=7).as_list() == ["wa1", "bf", "7"]
    assert SubIds(channel="wa1", deal_id=7).as_list() == ["wa1", "7"]


def _listing(**overrides) -> dict:
    base = {
        "marketplace": "shopee",
        "external_id": "1",
        "canonical_url": "https://shopee.com.br/product/1/1",
        "title": "SSD 1TB",
        "image_url": None,
        "price": Decimal("399.90"),
        "list_price": None,
        "available": True,
        "seller_external_id": None,
        "seller_name": None,
        "seller_is_official": None,
        "rating": None,
        "rating_count": None,
        "sold_count": None,
        "coupon_code": None,
        "category_hint": None,
        "data_origin": "mock",
        "raw": {},
    }
    return {**base, **overrides}


def test_raw_listing_is_frozen_and_defaults():
    item = RawListing(**_listing())
    assert item.currency == "BRL" and item.identifiers == {}
    with pytest.raises(ValidationError):
        item.title = "outro"


@pytest.mark.parametrize("field", ["price", "list_price", "rating"])
def test_raw_listing_rejects_float_money(field):
    with pytest.raises(ValidationError, match="float"):
        RawListing(**_listing(**{field: 399.9}))


def test_raw_listing_rejects_non_positive_price():
    with pytest.raises(ValidationError):
        RawListing(**_listing(price=Decimal("0")))


def test_raw_listing_rejects_unknown_marketplace():
    with pytest.raises(ValidationError):
        RawListing(**_listing(marketplace="ebay"))


def test_affiliate_link_result_model():
    r = AffiliateLinkResult(
        url="https://mock.zapofertas.invalid/shopee/1?sub=wa1",
        short_url=None,
        tracking_id=None,
        sub_ids=["wa1"],
        generated_by="mock",
    )
    assert r.url.host == "mock.zapofertas.invalid"


def test_default_registry_local_has_four_mocks(settings_local):
    reg = build_registry(settings_local)
    assert set(reg) == {"shopee", "aliexpress", "amazon", "mercadolivre"}
    assert all(c.data_origin == "mock" for c in reg.values())


def test_default_registry_production_has_no_mocks(settings_prod_mock_flag_on):
    assert build_registry(settings_prod_mock_flag_on) == {}


def test_aliexpress_enabled_replaces_only_its_mock(settings_local):
    from pydantic import SecretStr

    settings = settings_local.model_copy(
        update={
            "aliexpress_enabled": True,
            "aliexpress_app_key": "test",
            "aliexpress_app_secret": SecretStr("test"),
            "aliexpress_tracking_id": "test",
        }
    )
    registry = build_registry(settings)
    assert isinstance(registry["aliexpress"], AliExpressConnector)
    assert registry["shopee"].data_origin == "mock"
