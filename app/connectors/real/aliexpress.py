"""AliExpress Open Platform, APIs de afiliado via /sync (HMAC-SHA256)."""

import hmac
import re
import time
from collections.abc import Callable
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from app.connectors.base import AffiliateLinkResult, Capability, RawListing, SubIds
from app.connectors.http import ResilientClient
from app.connectors.mock.aliexpress import _rating_from_evaluate_rate
from app.connectors.mock.base import build_listings, dig, positive_or_none, to_int, to_str
from app.connectors.real.response import json_object, unexpected

if TYPE_CHECKING:
    from app.catalog.seed import CategorySpec

ALIEXPRESS_BASE_URL = "https://api-sg.aliexpress.com"
_PREFIX = "aliexpress.affiliate."
_MARKET = {"target_currency": "BRL", "target_language": "PT"}


def _price(node: dict[str, Any], name: str, currency: str) -> Decimal | None:
    for field in (f"target_{name}", name):
        if node.get(f"{field}_currency") == currency:
            value = positive_or_none(node.get(field))
            if value is not None:
                return value
    return None


def _offer(node: dict[str, Any]) -> dict[str, Any] | None:
    external_id = str(node.get("product_id", ""))
    price = _price(node, "sale_price", "BRL")
    if price is None or not re.fullmatch(r"[0-9]{1,19}", external_id):
        return None
    # A API de afiliados não confirma estoque e nem tributos de checkout para o CEP.
    return {
        "external_id": external_id,
        "canonical_url": node["product_detail_url"],
        "title": node["product_title"],
        "image_url": node.get("product_main_image_url") or None,
        "price": price,
        "list_price": _price(node, "original_price", "BRL"),
        "currency": "BRL",
        "available": False,
        "seller_external_id": to_str(node.get("shop_id")),
        "seller_name": to_str(node.get("shop_name")),
        "seller_is_official": None,
        "rating": _rating_from_evaluate_rate(node.get("evaluate_rate")),
        "rating_count": None,
        "sold_count": to_int(node.get("lastest_volume")),
        "coupon_code": None,
        "identifiers": {"ae_product": external_id},
        "category_hint": None,
        "international": True,
    }


class AliExpressConnector:
    marketplace = "aliexpress"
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
        app_key: str,
        secret: str,
        tracking_id: str,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.client = client
        self._app_key = app_key
        self._secret = secret
        self._tracking_id = tracking_id
        self._clock = clock

    def _request(self, method: str, operation: str, **business: str) -> dict[str, Any]:
        name = _PREFIX + method
        parameters = {
            **business,
            "app_key": self._app_key,
            "method": name,
            "timestamp": str(int(self._clock() * 1000)),
            "sign_method": "sha256",
            "format": "json",
            "v": "2.0",
            "tracking_id": self._tracking_id,
        }
        signed = "".join(k + parameters[k] for k in sorted(parameters))
        parameters["sign"] = (
            hmac.digest(self._secret.encode(), signed.encode(), "sha256").hex().upper()
        )
        response = self.client.request("POST", "/sync", operation=operation, data=parameters)
        payload = json_object(response, self.marketplace, operation)
        envelope = dig(payload, f"{name.replace('.', '_')}_response", "resp_result")
        if payload.get("error_response") or not isinstance(envelope, dict):
            raise unexpected(self.marketplace, operation, "envelope da API AliExpress inválido")
        if str(envelope.get("resp_code")) != "200":
            raise unexpected(self.marketplace, operation, "operação da API AliExpress recusada")
        result = envelope.get("result")
        if not isinstance(result, dict):
            raise unexpected(self.marketplace, operation, "resultado da API AliExpress inválido")
        return result

    def _products(self, method: str, operation: str, **business: str) -> list[RawListing]:
        result = self._request(method, operation, **_MARKET, **business)
        rows = dig(result, "products", "product")
        if rows is None and str(result.get("current_record_count")) == "0":
            return []
        if not isinstance(rows, list):
            raise unexpected(self.marketplace, operation, "envelope de ofertas AliExpress inválido")
        products = build_listings(self.marketplace, rows, _offer, self.data_origin)
        if rows and not products:
            raise unexpected(
                self.marketplace, operation, "resposta sem ofertas com preço BRL válido"
            )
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
            "hotproduct.query",
            "discover",
            keywords=keyword,
            ship_to_country="BR",
            page_no="1",
            page_size=str(page_size),
        )[:page_size]

    def get_item(self, external_id: str) -> RawListing | None:
        if not re.fullmatch(r"[0-9]{1,19}", external_id):
            return None
        items = self._products(
            "productdetail.get", "get_item", product_ids=external_id, country="BR"
        )
        return next((item for item in items if item.external_id == external_id), None)

    def make_affiliate_link(self, canonical_url: str, sub_ids: SubIds) -> AffiliateLinkResult:
        if "," in canonical_url:
            raise unexpected(
                self.marketplace, "affiliate_link", "URL do produto contém separador de lote"
            )
        result = self._request(
            "link.generate", "affiliate_link", promotion_link_type="0", source_values=canonical_url
        )
        links = dig(result, "promotion_links", "promotion_link")
        if (
            not isinstance(links, list)
            or len(links) != 1
            or dig(links, 0, "source_value") != canonical_url
        ):
            raise unexpected(
                self.marketplace, "affiliate_link", "link AliExpress não corresponde ao produto"
            )
        url = dig(links, 0, "promotion_link")
        # A documentação exemplifica http no domínio do encurtador. Persiste somente HTTPS.
        if isinstance(url, str) and url.startswith("http://s.click.aliexpress.com/"):
            url = "https://" + url.removeprefix("http://")
        try:
            return AffiliateLinkResult(
                url=url,
                short_url=None,
                tracking_id=self._tracking_id,
                sub_ids=[],
                generated_by="api",
            )
        except ValidationError:
            raise unexpected(
                self.marketplace, "affiliate_link", "link AliExpress inválido"
            ) from None
