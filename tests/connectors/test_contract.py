"""Testes de contrato: todo conector (mock agora, real na fase 7) cumpre o Protocol."""

from decimal import Decimal

import pytest

from app.catalog.seed import CategorySpec
from app.connectors.base import Capability, MarketplaceConnector, SubIds, UnsupportedCapability
from app.connectors.mock import AliExpressMock, AmazonMock, MercadoLivreMock, ShopeeMock

CONNECTORS = [ShopeeMock(), AliExpressMock(), AmazonMock(), MercadoLivreMock()]


@pytest.mark.parametrize("c", CONNECTORS, ids=lambda c: c.marketplace)
class TestConnectorContract:
    def test_is_a_marketplace_connector(self, c):
        assert isinstance(c, MarketplaceConnector)
        assert c.data_origin == "mock"

    def test_discover_returns_valid_listings(self, c, gpu_category):
        if (
            Capability.DISCOVER_DEALS not in c.capabilities
            and Capability.SEARCH not in c.capabilities
        ):
            pytest.skip()
        items = c.discover(gpu_category, limit=50)
        assert items and all(
            i.marketplace == c.marketplace and i.data_origin == c.data_origin for i in items
        )
        assert all(isinstance(i.price, Decimal) and i.price > 0 for i in items)

    def test_discover_respects_limit(self, c, gpu_category):
        assert len(c.discover(gpu_category, limit=2)) == 2

    def test_discover_unknown_category_returns_empty(self, c):
        assert c.discover(CategorySpec(slug="nao-existe", name="X"), limit=10) == []

    @pytest.mark.parametrize("slug", ["placas-de-video", "ssd-armazenamento", "smartphones"])
    def test_fixture_per_category_has_at_least_five_items(self, c, slug):
        items = c.discover(CategorySpec(slug=slug, name=slug), limit=100)
        assert len(items) >= 5
        assert all(i.category_hint == slug for i in items)

    def test_get_item_roundtrip(self, c, gpu_category):
        first = c.discover(gpu_category, limit=1)[0]
        assert c.get_item(first.external_id) == first
        assert c.get_item("does-not-exist") is None

    def test_affiliate_link_matches_capability(self, c):
        if Capability.AFFILIATE_LINK in c.capabilities:
            r = c.make_affiliate_link("https://example.com/p/1", SubIds(channel="wa1"))
            assert r.url.host == "mock.zapofertas.invalid" and r.generated_by == "mock"
        else:
            with pytest.raises(UnsupportedCapability):
                c.make_affiliate_link("https://example.com/p/1", SubIds(channel="wa1"))


EXPECTED_CAPABILITIES = {
    "shopee": {"discover_deals", "search", "get_item", "price", "availability", "affiliate_link"},
    "aliexpress": {
        "discover_deals",
        "search",
        "get_item",
        "price",
        "availability",
        "coupons",
        "affiliate_link",
    },
    "amazon": {"search", "get_item", "price", "availability", "affiliate_link"},
    "mercadolivre": {"search", "get_item", "price", "availability"},
}


@pytest.mark.parametrize("c", CONNECTORS, ids=lambda c: c.marketplace)
def test_declared_capabilities_follow_research(c):
    assert {cap.value for cap in c.capabilities} == EXPECTED_CAPABILITIES[c.marketplace]


@pytest.mark.parametrize(
    "c", [c for c in CONNECTORS if Capability.AFFILIATE_LINK in c.capabilities], ids=str
)
def test_mock_affiliate_link_format(c, gpu_category):
    item = c.discover(gpu_category, limit=1)[0]
    r = c.make_affiliate_link(str(item.canonical_url), SubIds(channel="wa1", deal_id=42))
    assert str(r.url) == (
        f"https://mock.zapofertas.invalid/{c.marketplace}/{item.external_id}?sub=wa1-42"
    )
    assert r.sub_ids == ["wa1", "42"] and r.short_url is None
