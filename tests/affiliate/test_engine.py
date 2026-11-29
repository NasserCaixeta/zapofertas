"""Motor de afiliados: validação de URL por marketplace e geração via conector."""

import pytest

from app.affiliate.engine import ChannelRef, generate_affiliate_link, validate_affiliate_url
from app.connectors.base import AffiliateLinkResult, Capability
from app.connectors.mock import MercadoLivreMock, ShopeeMock
from app.publishing.config import load_publishing_config

AFF = load_publishing_config().affiliate
MOCK = "https://mock.zapofertas.invalid/shopee/123?sub=ch7"


@pytest.mark.parametrize(
    ("url", "marketplace", "origin", "channel_type", "expected"),
    [
        ("https://shopee.com.br/x", "shopee", "real", "whatsapp_group", None),
        ("https://s.shopee.com.br/abc", "shopee", "real", "telegram_channel", None),
        ("https://shope.ee/abc", "shopee", "real", "dry_run", None),
        ("https://SHOPEE.com.br./x", "shopee", "real", "dry_run", None),
        ("https://evilshopee.com.br/x", "shopee", "real", "dry_run", "host_not_allowed"),
        ("https://shopee.com.br.evil.io/x", "shopee", "real", "dry_run", "host_not_allowed"),
        ("https://aliexpress.com/x", "shopee", "real", "dry_run", "host_not_allowed"),
        ("http://shopee.com.br/x", "shopee", "real", "dry_run", "not_https"),
        ("https://u:p@shopee.com.br/x", "shopee", "real", "dry_run", "userinfo"),
        ("https://shopee.com.br:8443/x", "shopee", "real", "dry_run", "bad_port"),
        ("https://s.click.aliexpress.com/e/x", "aliexpress", "real", "dry_run", None),
        ("javascript:alert(1)", "shopee", "real", "dry_run", "not_https"),
        ("", "shopee", "real", "dry_run", "not_https"),
        (MOCK, "shopee", "mock", "dry_run", None),
        (MOCK, "shopee", "mock", "whatsapp_group", "mock_host_not_allowed"),
        (MOCK, "shopee", "real", "dry_run", "mock_host_not_allowed"),
        ("https://shopee.com.br/x", "desconhecido", "real", "dry_run", "host_not_allowed"),
    ],
)
def test_validate_affiliate_url(url, marketplace, origin, channel_type, expected):
    got = validate_affiliate_url(
        url, marketplace=marketplace, data_origin=origin, channel_type=channel_type, cfg=AFF
    )
    assert got == expected


def _gen(connector, *, channel_type="dry_run", origin="mock", marketplace="shopee"):
    return generate_affiliate_link(
        connector,
        canonical_url="https://shopee.com.br/product/1/123",
        marketplace=marketplace,
        data_origin=origin,
        channel=ChannelRef(id=7, type=channel_type),
        deal_id=42,
        cfg=AFF,
    )


def test_missing_connector_or_capability_is_unsupported():
    for connector in (None, MercadoLivreMock()):
        out = _gen(connector, marketplace="mercadolivre")
        assert not out.ok and out.reason == "affiliate_unsupported" and not out.retryable
    assert Capability.AFFILIATE_LINK not in MercadoLivreMock.capabilities


class _Raising(ShopeeMock):
    def make_affiliate_link(self, canonical_url, sub_ids):
        raise RuntimeError("timeout")


class _Returning(ShopeeMock):
    def __init__(self, url, short_url=None):
        self._url, self._short = url, short_url

    def make_affiliate_link(self, canonical_url, sub_ids):
        return AffiliateLinkResult(
            url=self._url,
            short_url=self._short,
            tracking_id="trk",
            sub_ids=sub_ids.as_list(),
            generated_by="api",
        )


def test_connector_error_is_retryable():
    out = _gen(_Raising())
    assert not out.ok and out.reason == "affiliate_link_failed" and out.retryable


def test_host_outside_allowlist_is_invalid():
    out = _gen(_Returning("https://phishing.example/x"), origin="real")
    assert not out.ok and out.reason == "affiliate_link_invalid" and not out.retryable
    assert out.url == "https://phishing.example/x"  # guardado para auditoria


def test_invalid_short_url_is_invalid():
    out = _gen(_Returning("https://shopee.com.br/x", "https://bit.ly/x"), origin="real")
    assert not out.ok and out.reason == "affiliate_link_invalid"


def test_real_link_ok_prefers_short_url():
    out = _gen(_Returning("https://shopee.com.br/x", "https://s.shopee.com.br/y"), origin="real")
    assert out.ok and out.public_url == "https://s.shopee.com.br/y"
    assert out.tracking_id == "trk" and out.generated_by == "api"


def test_mock_connector_ok_with_sub_ids():
    out = _gen(ShopeeMock())
    assert out.ok, out
    assert out.sub_ids == ["ch7", "zapofertas", "42"]
    assert out.generated_by == "mock" and out.public_url.startswith(
        "https://mock.zapofertas.invalid"
    )


def test_mock_link_refused_for_real_channel():
    out = _gen(ShopeeMock(), channel_type="whatsapp_group")
    assert not out.ok and out.reason == "affiliate_link_invalid"


def test_affiliate_url_rejects_line_breaks():
    assert (
        validate_affiliate_url(
            "https://shopee.com.br/x\nindesejado",
            marketplace="shopee",
            data_origin="real",
            channel_type="dry_run",
            cfg=load_publishing_config().affiliate,
        )
        == "invalid_characters"
    )
