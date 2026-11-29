"""Shopee Affiliate Open API Brasil, GraphQL com assinatura SHA256 do corpo."""

import hashlib
import json
import re
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from app.connectors.base import AffiliateLinkResult, Capability, RawListing, SubIds
from app.connectors.http import ResilientClient
from app.connectors.mock.base import build_listings, dig, positive_or_none, rating_or_none, to_int
from app.connectors.real.response import json_object, string_literal, unexpected

if TYPE_CHECKING:
    from app.catalog.seed import CategorySpec

SHOPEE_BASE_URL = "https://open-api.affiliate.shopee.com.br"
_FIELDS = (
    "itemId shopId productName productLink imageUrl priceMin priceMax ratingStar sales shopName"
)


def _offer(node: dict[str, Any]) -> dict[str, Any] | None:
    item_id = str(node.get("itemId", ""))
    price = positive_or_none(node.get("priceMin"))
    if not re.fullmatch(r"[0-9]{1,19}", item_id) or price is None:
        return None
    # A API de ofertas não confirma estoque por variação. PRICE registra o menor valor.
    return {
        "external_id": item_id,
        "canonical_url": node["productLink"],
        "title": node["productName"],
        "image_url": node.get("imageUrl") or None,
        "price": price,
        "list_price": None,
        "available": False,
        "seller_external_id": str(node["shopId"]) if node.get("shopId") is not None else None,
        "seller_name": node.get("shopName") or None,
        "seller_is_official": None,
        "rating": rating_or_none(node.get("ratingStar")),
        "rating_count": None,
        "sold_count": to_int(node.get("sales")),
        "coupon_code": None,
        "identifiers": {"shopee_item": item_id},
        "category_hint": None,
    }


class ShopeeConnector:
    marketplace = "shopee"
    data_origin = "real"
    capabilities = frozenset(
        {
            Capability.DISCOVER_DEALS,
            Capability.SEARCH,
            Capability.GET_ITEM,
            Capability.PRICE,
            Capability.AFFILIATE_LINK,
        }
    )

    def __init__(
        self,
        client: ResilientClient,
        app_id: str,
        secret: str,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.client = client
        self._app_id = app_id
        self._secret = secret
        self._clock = clock

    def _graphql(self, query: str, operation: str) -> dict[str, Any]:
        body = json.dumps({"query": query}, ensure_ascii=False, separators=(",", ":")).encode()
        timestamp = str(int(self._clock()))
        signed = (self._app_id + timestamp).encode() + body + self._secret.encode()
        digest = hashlib.sha256(signed).hexdigest()
        authorization = (
            f"SHA256 Credential={self._app_id}, Timestamp={timestamp}, Signature={digest}"
        )
        response = self.client.request(
            "POST",
            "/graphql",
            operation=operation,
            content=body,
            headers={"Authorization": authorization, "Content-Type": "application/json"},
        )
        payload = json_object(response, self.marketplace, operation)
        if payload.get("errors"):
            errors = payload["errors"]
            error_codes = (
                [dig(error, "extensions", "code") for error in errors]
                if isinstance(errors, list)
                else []
            )
            raise unexpected(
                self.marketplace,
                operation,
                "erro GraphQL retornado pela Shopee",
                retryable=any(str(code) == "10030" for code in error_codes),
            )
        data = payload.get("data")
        if not isinstance(data, dict):
            raise unexpected(self.marketplace, operation, "envelope GraphQL sem objeto data")
        return data

    def _products(self, filters: str, operation: str) -> list[RawListing]:
        data = self._graphql(
            f"query {{ productOfferV2({filters}) {{ nodes {{ {_FIELDS} }} }} }}", operation
        )
        nodes = dig(data, "productOfferV2", "nodes")
        if not isinstance(nodes, list):
            raise unexpected(self.marketplace, operation, "envelope GraphQL de ofertas inválido")
        products = build_listings(self.marketplace, nodes, _offer, self.data_origin)
        if nodes and not products:
            raise unexpected(self.marketplace, operation, "envelope GraphQL sem ofertas válidas")
        return products

    def discover(self, category: "CategorySpec", limit: int) -> list[RawListing]:
        if limit <= 0:
            return []
        keywords = category.config.get("keywords")
        keyword = (
            next(
                (word for word in keywords if isinstance(word, str) and word.strip()), category.name
            )
            if isinstance(keywords, list)
            else category.name
        )
        page_size = min(limit, 50)
        return self._products(
            f"keyword: {string_literal(keyword)}, limit: {page_size}", "discover"
        )[:page_size]

    def get_item(self, external_id: str) -> RawListing | None:
        if not re.fullmatch(r"[0-9]{1,19}", external_id):
            return None
        items = self._products(f"itemId: {external_id}, limit: 1", "get_item")
        return next((item for item in items if item.external_id == external_id), None)

    def make_affiliate_link(self, canonical_url: str, sub_ids: SubIds) -> AffiliateLinkResult:
        subs = sub_ids.as_list()
        query = (
            "mutation { generateShortLink(input: { originUrl: "
            f"{string_literal(canonical_url)}, subIds: {json.dumps(subs, ensure_ascii=False)}"
            " }) { shortLink } }"
        )
        data = self._graphql(query, "affiliate_link")
        try:
            return AffiliateLinkResult(
                url=dig(data, "generateShortLink", "shortLink"),
                short_url=None,
                tracking_id=None,
                sub_ids=subs,
                generated_by="api",
            )
        except ValidationError:
            raise unexpected(self.marketplace, "affiliate_link", "link Shopee inválido") from None
