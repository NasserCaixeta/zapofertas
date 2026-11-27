"""Amazon Creators API — `SearchItems` (OffersV2). Fora do MVP: só mock."""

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

FIXTURE_DIR = FIXTURES_ROOT / "amazon"
UNAVAILABLE_TYPES = {"OUT_OF_STOCK", "UNAVAILABLE"}


def _fields(it: dict[str, Any]) -> dict[str, Any] | None:
    listing = dig(it, "offersV2", "listings", 0) or {}
    price = positive_or_none(dig(listing, "price", "money", "amount"))
    if price is None:
        return None
    asin = to_str(it["asin"])
    merchant = listing.get("merchantInfo") or {}
    merchant_name = to_str(merchant.get("name"))
    identifiers = {"asin": asin}
    ean = to_str(dig(it, "itemInfo", "externalIds", "eans", "displayValues", 0))
    if ean:
        identifiers["ean"] = ean
    availability = to_str(dig(listing, "availability", "type"))
    return {
        "external_id": asin,
        "canonical_url": it["detailPageURL"],
        "title": dig(it, "itemInfo", "title", "displayValue"),
        "image_url": to_str(dig(it, "images", "primary", "large", "url")),
        "price": price,
        "list_price": positive_or_none(dig(listing, "price", "savingBasis", "money", "amount")),
        "currency": to_str(dig(listing, "price", "money", "currency")) or "BRL",
        "available": availability not in UNAVAILABLE_TYPES,
        "seller_external_id": to_str(merchant.get("id")),
        "seller_name": merchant_name,
        "seller_is_official": (
            merchant_name.lower().startswith("amazon") if merchant_name else None
        ),
        "rating": rating_or_none(dig(it, "customerReviews", "starRating", "value")),
        "rating_count": to_int(dig(it, "customerReviews", "count")),
        "sold_count": None,
        "coupon_code": None,
        "identifiers": identifiers,
        "category_hint": None,
    }


def parse(payload: dict[str, Any], *, data_origin: DataOrigin = "mock") -> list[RawListing]:
    items = dig(payload, "searchResult", "items") or []
    return build_listings("amazon", items, _fields, data_origin)


class AmazonMock(MockConnector):
    marketplace = "amazon"
    capabilities = frozenset(
        {
            Capability.SEARCH,
            Capability.GET_ITEM,
            Capability.PRICE,
            Capability.AVAILABILITY,
            Capability.AFFILIATE_LINK,
        }
    )
    FIXTURE_DIR = FIXTURE_DIR
    parser = staticmethod(parse)
