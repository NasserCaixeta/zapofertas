"""AliExpress Affiliate API — `aliexpress.affiliate.hotproduct.query`. Parser reaproveitável."""

from decimal import Decimal
from typing import Any

from app.connectors.base import Capability, DataOrigin, RawListing
from app.connectors.mock.base import (
    FIXTURES_ROOT,
    MockConnector,
    build_listings,
    dig,
    positive_or_none,
    to_int,
    to_str,
)
from app.connectors.money import parse_rating

FIXTURE_DIR = FIXTURES_ROOT / "aliexpress"
RESPONSE_KEY = "aliexpress_affiliate_hotproduct_query_response"


def _rating_from_evaluate_rate(value: Any) -> Decimal | None:
    """`evaluate_rate` é % de avaliações positivas ("96.0%"); converte para escala 0–5."""
    text = to_str(value)
    if text is None:
        return None
    pct = parse_rating(text.rstrip("%"), scale_max=Decimal("100"))
    if not pct:
        return None
    return parse_rating(pct / 20)


def _fields(p: dict[str, Any]) -> dict[str, Any] | None:
    price = positive_or_none(p.get("target_sale_price") or p.get("sale_price"))
    if price is None:
        return None
    product_id = to_str(p["product_id"])
    stock = to_int(p.get("available_stock"))
    return {
        "external_id": product_id,
        "canonical_url": p["product_detail_url"],
        "title": p["product_title"],
        "image_url": to_str(p.get("product_main_image_url")),
        "price": price,
        "list_price": positive_or_none(p.get("target_original_price") or p.get("original_price")),
        "currency": to_str(p.get("target_sale_price_currency")) or "BRL",
        "available": stock is None or stock > 0,
        "seller_external_id": to_str(p.get("shop_id")),
        "seller_name": to_str(p.get("shop_name")),
        "seller_is_official": None,
        "rating": _rating_from_evaluate_rate(p.get("evaluate_rate")),
        "rating_count": None,
        "sold_count": to_int(p.get("lastest_volume")),
        "coupon_code": to_str(dig(p, "promo_code_info", "promo_code")),
        "identifiers": {"ae_product": product_id},
        "category_hint": None,
        # Hipótese: hotproduct lista ofertas cross-border; o conector real (fase 7) deve
        # decidir pelo país de envio do payload.
        "international": True,
    }


def parse(payload: dict[str, Any], *, data_origin: DataOrigin = "mock") -> list[RawListing]:
    products = dig(payload, RESPONSE_KEY, "resp_result", "result", "products", "product") or []
    return build_listings("aliexpress", products, _fields, data_origin)


class AliExpressMock(MockConnector):
    marketplace = "aliexpress"
    capabilities = frozenset(
        {
            Capability.DISCOVER_DEALS,
            Capability.SEARCH,
            Capability.GET_ITEM,
            Capability.PRICE,
            Capability.AVAILABILITY,
            Capability.COUPONS,
            Capability.AFFILIATE_LINK,
        }
    )
    FIXTURE_DIR = FIXTURE_DIR
    parser = staticmethod(parse)
