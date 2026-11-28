"""Parsers dos payloads nativos (fixtures) — os mesmos que o conector real usará."""

import copy
import json
from decimal import Decimal
from pathlib import Path

import pytest

from app.connectors.mock import aliexpress, amazon, mercadolivre, shopee
from app.connectors.mock.base import load_fixture

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "marketplaces"
MODULES = {
    "shopee": shopee,
    "aliexpress": aliexpress,
    "amazon": amazon,
    "mercadolivre": mercadolivre,
}

# Item 3 de placas-de-video (sem original_price/rating/vendedor) e item 4 (indisponível).
NO_OPTIONALS = {
    "shopee": "22000000013",
    "aliexpress": "1005008000013",
    "amazon": "B0ZAPM0013",
    "mercadolivre": "MLB4000000013",
}
UNAVAILABLE = {
    "shopee": "22000000014",
    "aliexpress": "1005008000014",
    "amazon": "B0ZAPM0014",
    "mercadolivre": "MLB4000000014",
}
# Item 2 de ssd-armazenamento: R$ 1.299,90 em todos os marketplaces.
SSD_1299 = {
    "shopee": "22000000022",
    "aliexpress": "1005008000022",
    "amazon": "B0ZAPM0022",
    "mercadolivre": "MLB4000000022",
}

AE_RESP = "aliexpress_affiliate_hotproduct_query_response"


def _set(path, value):
    def apply(payload):
        node = payload
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = value

    return apply


CORRUPT_FIRST_PRICE = {
    "shopee": _set(["data", "productOfferV2", "nodes", 0, "priceMin"], "abc"),
    "aliexpress": _set(
        [AE_RESP, "resp_result", "result", "products", "product", 0, "target_sale_price"], "abc"
    ),
    "amazon": _set(
        ["searchResult", "items", 0, "offersV2", "listings", 0, "price", "money", "amount"], "abc"
    ),
    "mercadolivre": _set(["results", 0, "body", "price"], "abc"),
}


def _parse(mkt: str, slug: str):
    module = MODULES[mkt]
    return {
        i.external_id: i
        for i in module.parse(load_fixture(module.FIXTURE_DIR / f"discover_{slug}.json"))
    }


@pytest.mark.parametrize("mkt", MODULES)
def test_item_without_optional_fields_parses_to_none(mkt):
    item = _parse(mkt, "placas-de-video")[NO_OPTIONALS[mkt]]
    assert item.list_price is None and item.rating is None
    assert item.seller_external_id is None and item.seller_name is None
    assert item.seller_is_official is None
    assert item.price > 0


@pytest.mark.parametrize("mkt", MODULES)
def test_unavailable_item_has_available_false(mkt):
    items = _parse(mkt, "placas-de-video")
    assert items[UNAVAILABLE[mkt]].available is False
    assert sum(1 for i in items.values() if not i.available) == 1


@pytest.mark.parametrize("mkt", MODULES)
def test_prices_are_exact_decimals(mkt):
    item = _parse(mkt, "ssd-armazenamento")[SSD_1299[mkt]]
    assert item.price == Decimal("1299.90") and isinstance(item.price, Decimal)
    assert item.list_price == Decimal("1599.90")


@pytest.mark.parametrize("mkt", MODULES)
def test_accessory_present_in_smartphones(mkt):
    titles = [i.title.lower() for i in _parse(mkt, "smartphones").values()]
    assert any(t.startswith("capa para galaxy s24") for t in titles)


@pytest.mark.parametrize("mkt", MODULES)
def test_parse_marks_data_origin_and_keeps_raw(mkt):
    module = MODULES[mkt]
    payload = load_fixture(module.FIXTURE_DIR / "discover_smartphones.json")
    items = module.parse(payload, data_origin="real")
    assert items and all(i.data_origin == "real" and i.raw for i in items)
    assert all(i.marketplace == mkt and i.currency == "BRL" for i in items)


@pytest.mark.parametrize("mkt", MODULES)
def test_parse_skips_malformed_items_without_crashing(mkt):
    module = MODULES[mkt]
    payload = load_fixture(module.FIXTURE_DIR / "discover_smartphones.json")
    good = len(module.parse(payload))
    broken = copy.deepcopy(payload)
    CORRUPT_FIRST_PRICE[mkt](broken)
    assert len(module.parse(broken)) == good - 1


@pytest.mark.parametrize("mkt", MODULES)
def test_parse_empty_payload_returns_empty(mkt):
    assert MODULES[mkt].parse({}) == []


def test_fixture_meta_marks_unverified():
    files = sorted(FIXTURES.rglob("*.json"))
    assert len(files) >= 12
    for path in files:
        meta = json.loads(path.read_text(encoding="utf-8"))["_meta"]
        assert meta["schema_status"] == "unverified", path
        assert meta["source"].startswith("https://"), path


def test_load_fixture_never_produces_floats():
    payload = load_fixture(MODULES["amazon"].FIXTURE_DIR / "discover_ssd-armazenamento.json")

    def walk(node):
        if isinstance(node, dict):
            for v in node.values():
                yield from walk(v)
        elif isinstance(node, list):
            for v in node:
                yield from walk(v)
        else:
            yield node

    assert not any(isinstance(v, float) for v in walk(payload))


def test_shopee_parser_three_decimal_price_and_rating():
    payload = load_fixture(shopee.FIXTURE_DIR / "discover_smartphones.json")
    node = payload["data"]["productOfferV2"]["nodes"][0]
    node["priceMin"] = "1299.900"
    node["ratingStar"] = "4.875"
    item = next(i for i in shopee.parse(payload) if i.external_id == str(node["itemId"]))
    assert item.price == Decimal("1299.90")
    assert item.rating == Decimal("4.88")


def test_aliexpress_parser_three_decimal_price():
    payload = load_fixture(aliexpress.FIXTURE_DIR / "discover_smartphones.json")
    product = payload[AE_RESP]["resp_result"]["result"]["products"]["product"][0]
    product["target_sale_price"] = "0.299"
    item = next(i for i in aliexpress.parse(payload) if i.external_id == str(product["product_id"]))
    assert item.price == Decimal("0.30")


def test_aliexpress_marks_international_and_others_domestic():
    from app.connectors.mock import AliExpressMock, ShopeeMock
    from app.connectors.mock.base import load_fixture

    ae = AliExpressMock()
    items = ae.parser(load_fixture(ae.FIXTURE_DIR / "discover_smartphones.json"))
    assert items and all(i.international for i in items)
    sp = ShopeeMock()
    items = sp.parser(load_fixture(sp.FIXTURE_DIR / "discover_smartphones.json"))
    assert items and not any(i.international for i in items)
    assert all(i.shipping_cost is None for i in items)
