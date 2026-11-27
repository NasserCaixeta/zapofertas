"""Shopee Affiliate Open API — `productOfferV2` (GraphQL). Parser reaproveitável."""

from typing import Any

from app.connectors.base import Capability, DataOrigin, RawListing
from app.connectors.mock.base import (
    FIXTURES_ROOT,
    MockConnector,
    build_listings,
    dig,
    positive_or_none,
    rating_or_none,
    to_int,
    to_str,
)

FIXTURE_DIR = FIXTURES_ROOT / "shopee"
OFFICIAL_SHOP_TYPES = {1}  # hipótese: 1 = Shopee Mall


def _fields(node: dict[str, Any]) -> dict[str, Any] | None:
    price = positive_or_none(node.get("priceMin") or node.get("price"))
    if price is None:
        return None
    item_id = to_str(node["itemId"])
    shop_id = to_str(node.get("shopId"))
    shop_type = node.get("shopType")
    stock = to_int(node.get("stock"))
    return {
        "external_id": item_id,
        "canonical_url": node["productLink"],
        "title": node["productName"],
        "image_url": to_str(node.get("imageUrl")),
        "price": price,
        "list_price": positive_or_none(node.get("priceBeforeDiscount")),
        "available": stock is None or stock > 0,
        "seller_external_id": shop_id,
        "seller_name": to_str(node.get("shopName")),
        "seller_is_official": (
            bool(OFFICIAL_SHOP_TYPES & set(shop_type)) if isinstance(shop_type, list) else None
        ),
        "rating": rating_or_none(node.get("ratingStar")),
        "rating_count": None,
        "sold_count": to_int(node.get("sales")),
        "coupon_code": None,
        "identifiers": {"shopee_item": item_id},
        "category_hint": None,
    }


def parse(payload: dict[str, Any], *, data_origin: DataOrigin = "mock") -> list[RawListing]:
    nodes = dig(payload, "data", "productOfferV2", "nodes") or []
    return build_listings("shopee", nodes, _fields, data_origin)


class ShopeeMock(MockConnector):
    marketplace = "shopee"
    capabilities = frozenset(
        {
            Capability.DISCOVER_DEALS,
            Capability.SEARCH,
            Capability.GET_ITEM,
            Capability.PRICE,
            Capability.AVAILABILITY,
            Capability.AFFILIATE_LINK,
        }
    )
    FIXTURE_DIR = FIXTURE_DIR
    parser = staticmethod(parse)
