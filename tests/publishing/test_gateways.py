from collections.abc import Callable

import httpx
import pytest

from app.core.config import Settings
from app.publishing.gateways import TelegramPublisher, WahaPublisher
from app.publishing.publishers import ChannelTarget, OutgoingMessage, build_publisher_registry

TELEGRAM = ChannelTarget(1, "telegram_channel", "-1001234", "Teste Telegram")
WAHA = ChannelTarget(2, "whatsapp_group", "1234@g.us", "Teste WhatsApp")
MESSAGE = OutgoingMessage(3, "key", "Texto", None, "https://shopee.com.br/item", "real")


def test_telegram_validates_channel_and_sends_marked_message():
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/getChat"):
            return httpx.Response(200, json={"ok": True, "result": {"type": "channel"}})
        assert request.url.path.endswith("/sendMessage")
        assert b"[TESTE]" in request.content
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 123}})

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        response = TelegramPublisher(client, "111:test", {TELEGRAM.external_id}).send(
            TELEGRAM, MESSAGE
        )
    assert response.ok and response.external_message_id == "123"


@pytest.mark.parametrize("case", ["rate_limit", "timeout", "upstream"])
def test_telegram_distinguishes_explicit_rejection_from_uncertain_send(case):
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/getChat"):
            return httpx.Response(200, json={"ok": True, "result": {"type": "channel"}})
        if case == "rate_limit":
            return httpx.Response(429, json={"ok": False, "error_code": 429})
        if case == "upstream":
            return httpx.Response(502)
        raise httpx.ReadTimeout("timeout", request=request)

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        publisher = TelegramPublisher(client, "111:test", {TELEGRAM.external_id})
        if case == "rate_limit":
            result = publisher.send(TELEGRAM, MESSAGE)
            assert not result.ok and result.retryable
        else:
            with pytest.raises(RuntimeError, match="entrega incerta"):
                publisher.send(TELEGRAM, MESSAGE)


def transport(*responses: object) -> Callable:
    items = iter(responses)

    def handle(request):
        response = next(items)
        if request.method == "POST":
            assert request.url.path == "/api/sendText"
            assert request.headers["X-Api-Key"] == "token"
        return httpx.Response(200, json=response)

    return handle


def test_waha_requires_admin_and_uses_gateway_id():
    with httpx.Client(
        transport=httpx.MockTransport(
            transport(
                {"status": "WORKING", "me": {"id": "111@c.us"}},
                [{"id": "111@c.us", "role": "admin"}],
                {"id": "waha-id"},
            )
        )
    ) as client:
        publisher = WahaPublisher(client, "http://waha:3000", "token", "default", {"1234@g.us"})
        assert publisher.send(WAHA, MESSAGE).external_message_id == "waha-id"


def test_waha_refuses_group_without_admin():
    with httpx.Client(
        transport=httpx.MockTransport(
            transport(
                {"status": "WORKING", "me": {"id": "111@c.us"}},
                [{"id": "111@c.us", "role": "participant"}],
            )
        )
    ) as client:
        publisher = WahaPublisher(client, "http://waha:3000", "token", "default", {"1234@g.us"})
        assert not publisher.send(WAHA, MESSAGE).ok


def test_registry_configuration_and_shadow_block(base_env):
    settings = Settings(
        telegram_bot_token="111:test",
        telegram_channel_ids=["-1001234"],
        shadow_mode=True,
        dry_run=False,
    )
    from app.publishing.killswitch import is_publishing_blocked

    assert is_publishing_blocked(settings, None)
    assert build_publisher_registry(settings).resolve("telegram_channel", dry_run=True).is_dry_run


def test_telegram_switch_after_preflight_stops_send():
    from app.publishing.publishers import PublicationBlocked

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/getChat")
        return httpx.Response(200, json={"ok": True, "result": {"type": "channel"}})

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        publisher = TelegramPublisher(
            client, "111:test", {TELEGRAM.external_id}, is_blocked=lambda: True
        )
        with pytest.raises(PublicationBlocked):
            publisher.send(TELEGRAM, MESSAGE)


def test_telegram_public_test_target_refused():
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/getChat")
        return httpx.Response(
            200, json={"ok": True, "result": {"type": "channel", "username": "public"}}
        )

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        assert (
            not TelegramPublisher(client, "111:test", {TELEGRAM.external_id})
            .send(TELEGRAM, MESSAGE)
            .ok
        )


def test_link_check_failure_is_retryable_before_send(monkeypatch):
    from dataclasses import replace

    from app.publishing import gateways
    from app.publishing.web_checks import LinkCheckUnavailable

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/getChat")
        return httpx.Response(200, json={"ok": True, "result": {"type": "channel"}})

    def temporary_failure(_url, _hosts):
        raise LinkCheckUnavailable

    monkeypatch.setattr(gateways, "affiliate_link_is_reachable", temporary_failure)
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        publisher = TelegramPublisher(client, "111:test", {TELEGRAM.external_id})
        result = publisher.send(TELEGRAM, replace(MESSAGE, affiliate_hosts=("shopee.com.br",)))
    assert not result.ok and result.retryable
