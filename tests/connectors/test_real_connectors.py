import hashlib
import hmac
import json
from urllib.parse import parse_qs

import fakeredis
import httpx
import pytest

from app.connectors.base import Capability, SubIds
from app.connectors.errors import UpstreamError
from app.connectors.http import ResilientClient
from app.connectors.real.aliexpress import ALIEXPRESS_BASE_URL, AliExpressConnector
from app.connectors.real.shopee import SHOPEE_BASE_URL, ShopeeConnector

SHOPEE_ITEM = {
    "itemId": 902,
    "shopId": 69,
    "productName": "GPU",
    "productLink": "https://shopee.com.br/product/69/902",
    "priceMin": "3400.90",
    "priceMax": "3500",
}

ALI_ITEM = {
    "product_id": 901,
    "product_title": "GPU",
    "product_detail_url": "https://www.aliexpress.com/item/901.html",
    "target_sale_price": "1400.90",
    "target_sale_price_currency": "BRL",
    "original_price": "300",
    "original_price_currency": "USD",
}


def _client(market, endpoint, handler):
    return ResilientClient(
        market,
        redis=fakeredis.FakeRedis(),
        base_url=endpoint,
        transport=httpx.MockTransport(handler),
        burst=10,
    )


def test_shopee_contract_signs_exact_graphql_bytes(gpu_category):
    def handle(request):
        signature = hashlib.sha256(
            b"42" + b"1700000000" + request.content + b"test-secret"
        ).hexdigest()
        assert request.headers["Authorization"] == (
            f"SHA256 Credential=42, Timestamp=1700000000, Signature={signature}"
        )
        assert request.url.path == "/graphql"
        query = json.loads(request.content)
        if "generateShortLink" in query["query"]:
            assert "wa1" in query["query"]
            return httpx.Response(
                200,
                json={"data": {"generateShortLink": {"shortLink": "https://s.shopee.com.br/x"}}},
            )
        if "itemId: 902" not in query["query"]:
            assert "keyword:" in query["query"] and "limit: 3" in query["query"]
        assert "stock" not in query["query"]
        return httpx.Response(200, json={"data": {"productOfferV2": {"nodes": [SHOPEE_ITEM]}}})

    with _client("shopee", SHOPEE_BASE_URL, handle) as client:
        shopee = ShopeeConnector(client, "42", "test-secret", clock=lambda: 1700000000)
        first = shopee.discover(gpu_category, 3)[0]
        assert first.data_origin == "real" and first.external_id == "902"
        assert str(first.price) == "3400.90" and first.list_price is None
        assert not first.available and Capability.AVAILABILITY not in shopee.capabilities
        assert shopee.get_item("902") == first
        generated = shopee.make_affiliate_link(str(first.canonical_url), SubIds(channel="wa1"))
        assert generated.url.host == "s.shopee.com.br" and generated.sub_ids == ["wa1"]


def _ali_response(method, payload):
    return {
        method.replace(".", "_") + "_response": {
            "resp_result": {"resp_code": 200, "result": payload}
        }
    }


def test_aliexpress_contract_signature_currency_and_link(gpu_category):
    def handle(request):
        assert request.url.path == "/sync"
        fields = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        sign = fields.pop("sign")
        encoded = "".join(k + fields[k] for k in sorted(fields))
        assert sign == hmac.new(b"test-secret", encoded.encode(), "sha256").hexdigest().upper()
        assert fields["timestamp"] == "1700000000000" and fields["sign_method"] == "sha256"
        assert fields["tracking_id"] == "private-identity"
        method = fields["method"]
        if method == "aliexpress.affiliate.link.generate":
            product = fields["source_values"]
            result = {
                "promotion_links": {
                    "promotion_link": [
                        {
                            "source_value": product,
                            "promotion_link": "https://s.click.aliexpress.com/e/x",
                        }
                    ]
                }
            }
        else:
            assert fields["target_currency"] == "BRL"
            if method == "aliexpress.affiliate.productdetail.get":
                assert fields["country"] == "BR" and fields["product_ids"] == "901"
            else:
                assert method == "aliexpress.affiliate.hotproduct.query"
                assert fields["ship_to_country"] == "BR" and fields["keywords"]
            result = {"products": {"product": [ALI_ITEM]}}
        return httpx.Response(200, json=_ali_response(method, result))

    with _client("aliexpress", ALIEXPRESS_BASE_URL, handle) as client:
        ali = AliExpressConnector(
            client, "key", "test-secret", "private-identity", clock=lambda: 1700000000
        )
        first = ali.discover(gpu_category, 3)[0]
        assert first.data_origin == "real" and first.external_id == "901"
        assert str(first.price) == "1400.90" and first.currency == "BRL"
        assert first.list_price is None and first.international and not first.available
        assert ali.get_item("901") == first
        generated = ali.make_affiliate_link(str(first.canonical_url), SubIds(channel="wa1"))
        assert generated.url.host == "s.click.aliexpress.com"
        assert generated.tracking_id == "private-identity" and generated.sub_ids == []


@pytest.mark.parametrize("response", [{"errors": [{"message": "rejected"}]}, {"data": {}}, []])
def test_shopee_rejects_bad_envelopes(gpu_category, response):
    with (
        _client("shopee", SHOPEE_BASE_URL, lambda _: httpx.Response(200, json=response)) as client,
        pytest.raises(UpstreamError),
    ):
        ShopeeConnector(client, "42", "test-secret").discover(gpu_category, 2)


def test_aliexpress_rejects_missing_currency_instead_of_guessing(gpu_category):
    method = "aliexpress.affiliate.hotproduct.query"
    broken = {key: value for key, value in ALI_ITEM.items() if key != "target_sale_price_currency"}
    result = _ali_response(method, {"products": {"product": [broken]}})
    with (
        _client(
            "aliexpress", ALIEXPRESS_BASE_URL, lambda _: httpx.Response(200, json=result)
        ) as client,
        pytest.raises(UpstreamError, match="ofertas"),
    ):
        AliExpressConnector(client, "key", "test-secret", "id").discover(gpu_category, 2)
