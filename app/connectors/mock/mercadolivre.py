"""Mercado Livre — recurso `/items/{id}` (via multiget). Sem API de link de afiliado."""

from typing import Any

from app.connectors.base import Capability, DataOrigin, RawListing
from app.connectors.mock.base import (
    FIXTURES_ROOT,
    MockConnector,
    build_listings,
    positive_or_none,
    to_int,
    to_str,
)

FIXTURE_DIR = FIXTURES_ROOT / "mercadolivre"


def _fields(body: dict[str, Any]) -> dict[str, Any] | None:
    price = positive_or_none(body.get("price"))
    if price is None:
        return None
    seller_id = to_str(body.get("seller_id"))
    quantity = to_int(body.get("available_quantity"))
    identifiers: dict[str, str] = {}
    catalog_id = to_str(body.get("catalog_product_id"))
    if catalog_id:
        identifiers["mlb_catalog"] = catalog_id
    for attr in body.get("attributes") or []:
        if isinstance(attr, dict) and attr.get("id") == "GTIN" and to_str(attr.get("value_name")):
            identifiers["gtin"] = to_str(attr["value_name"])
    pictures = body.get("pictures") or []
    image = to_str(pictures[0].get("secure_url")) if pictures else to_str(body.get("thumbnail"))
    return {
        "external_id": to_str(body["id"]),
        "canonical_url": body["permalink"],
        "title": body["title"],
        "image_url": image,
        "price": price,
        "list_price": positive_or_none(body.get("original_price")),
        "currency": to_str(body.get("currency_id")) or "BRL",
        "available": body.get("status") == "active" and (quantity is None or quantity > 0),
        "seller_external_id": seller_id,
        "seller_name": None,  # /items não traz nome do vendedor
        "seller_is_official": (body.get("official_store_id") is not None) if seller_id else None,
        "rating": None,  # /items não traz avaliação
        "rating_count": None,
        "sold_count": to_int(body.get("sold_quantity")),
        "coupon_code": None,
        "identifiers": identifiers,
        "category_hint": None,
    }


def parse(payload: dict[str, Any], *, data_origin: DataOrigin = "mock") -> list[RawListing]:
    bodies = [
        r["body"]
        for r in payload.get("results") or []
        if isinstance(r, dict) and r.get("code") == 200 and isinstance(r.get("body"), dict)
    ]
    return build_listings("mercadolivre", bodies, _fields, data_origin)


class MercadoLivreMock(MockConnector):
    marketplace = "mercadolivre"
    capabilities = frozenset(
        {Capability.SEARCH, Capability.GET_ITEM, Capability.PRICE, Capability.AVAILABILITY}
    )
    FIXTURE_DIR = FIXTURE_DIR
    parser = staticmethod(parse)
