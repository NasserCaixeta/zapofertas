"""Adaptadores para Telegram Bot API e WAHA."""

import re
from base64 import b64encode
from collections.abc import Callable

import httpx

from app.publishing.media import download_image
from app.publishing.publishers import (
    ChannelTarget,
    DeliveryResult,
    OutgoingMessage,
    PublicationBlocked,
)
from app.publishing.web_checks import LinkCheckUnavailable, affiliate_link_is_reachable

_TELEGRAM_ID = re.compile(r"-100[0-9]+")
_WAHA_ID = re.compile(r"[0-9-]+@g\.us")


class UncertainDelivery(RuntimeError):
    """O gateway pode ter aceitado a mensagem."""


class Gateway:
    is_dry_run = False

    def __init__(
        self, client: httpx.Client | None, origin: str, is_blocked: Callable[[], bool] | None
    ) -> None:
        self.client = client
        self.origin = origin.rstrip("/")
        self.is_blocked = is_blocked

    def request(self, method: str, path: str, **kwargs) -> httpx.Response:
        if self.client is not None:
            return self.client.request(method, self.origin + path, **kwargs)
        with httpx.Client(timeout=8, trust_env=False, follow_redirects=False) as client:
            return client.request(method, self.origin + path, **kwargs)

    def preflight(self, method: str, path: str, **kwargs) -> object:
        response = self.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()

    def link_problem(self, message: OutgoingMessage) -> DeliveryResult | None:
        if not message.affiliate_hosts:
            return None
        try:
            valid = affiliate_link_is_reachable(message.link_url, message.affiliate_hosts)
        except LinkCheckUnavailable:
            return DeliveryResult(False, retryable=True, error="verificação do link indisponível")
        return None if valid else DeliveryResult(False, error="link de afiliado indisponível")

    def send_request(self, path: str, **kwargs) -> httpx.Response:
        if self.is_blocked is not None and self.is_blocked():
            raise PublicationBlocked
        try:
            response = self.request("POST", path, **kwargs)
        except httpx.RequestError:
            raise UncertainDelivery("entrega incerta") from None
        if response.status_code >= 500 or response.status_code in (408, 425):
            raise UncertainDelivery("entrega incerta")
        return response

    def send_data(self, response: httpx.Response) -> dict:
        try:
            data = response.json()
        except ValueError:
            raise UncertainDelivery("entrega incerta") from None
        if not isinstance(data, dict):
            raise UncertainDelivery("entrega incerta")
        return data


class TelegramPublisher(Gateway):
    def __init__(
        self,
        client: httpx.Client | None,
        token: str,
        channel_ids: set[str],
        *,
        test_only: bool = True,
        is_blocked: Callable[[], bool] | None = None,
        image_hosts: tuple[str, ...] = (),
    ) -> None:
        super().__init__(client, "https://api.telegram.org", is_blocked)
        self.token = token
        self.channel_ids = channel_ids
        self.test_only = test_only
        self.image_hosts = image_hosts

    def send(self, channel: ChannelTarget, message: OutgoingMessage) -> DeliveryResult:
        target = channel.external_id
        if (
            channel.type != "telegram_channel"
            or target not in self.channel_ids
            or not _TELEGRAM_ID.fullmatch(target)
            or message.data_origin != "real"
        ):
            return DeliveryResult(False, error="destino Telegram não autorizado")
        try:
            data = self.preflight("POST", f"/bot{self.token}/getChat", json={"chat_id": target})
        except (httpx.HTTPError, ValueError):
            return DeliveryResult(False, retryable=True, error="consulta ao Telegram falhou")
        chat = data.get("result") if isinstance(data, dict) and data.get("ok") is True else None
        if (
            not isinstance(chat, dict)
            or chat.get("type") != "channel"
            or (self.test_only and (chat.get("username") or chat.get("active_usernames")))
        ):
            return DeliveryResult(False, error="canal Telegram incompatível com o modo atual")
        link_problem = self.link_problem(message)
        if link_problem is not None:
            return link_problem
        text = ("[TESTE]\n" if self.test_only else "") + message.text
        image = download_image(message.image_url, self.image_hosts) if len(text) <= 1024 else None
        if image is None:
            return self.send_text(target, text, html=True)
        response = self.send_request(
            f"/bot{self.token}/sendPhoto",
            data={"chat_id": target, "caption": text, "parse_mode": "HTML"},
            files={"photo": (image.name, image.content, image.content_type)},
        )
        return self._delivery_result(response, text)

    def send_text(self, chat_id: str, text: str, *, html: bool = False) -> DeliveryResult:
        payload = {
            "chat_id": chat_id,
            "text": text,
            "link_preview_options": {"is_disabled": True},
        }
        if html:
            payload["parse_mode"] = "HTML"
        response = self.send_request(f"/bot{self.token}/sendMessage", json=payload)
        return self._delivery_result(response, text)

    def _delivery_result(self, response: httpx.Response, text: str) -> DeliveryResult:
        data = self.send_data(response)
        if data.get("ok") is False:
            rate_limited = response.status_code == 429 and data.get("error_code") == 429
            parameters = data.get("parameters")
            retry_after = parameters.get("retry_after") if isinstance(parameters, dict) else None
            return DeliveryResult(
                False,
                retryable=rate_limited,
                error=f"Telegram HTTP {response.status_code}",
                retry_after_s=retry_after if type(retry_after) is int and retry_after > 0 else None,
            )
        result = data.get("result")
        message_id = result.get("message_id") if isinstance(result, dict) else None
        if (
            response.is_success
            and data.get("ok") is True
            and type(message_id) is int
            and message_id > 0
        ):
            return DeliveryResult(True, str(message_id), sent_text=text)
        raise UncertainDelivery("entrega incerta")


class WahaPublisher(Gateway):
    def __init__(
        self,
        client: httpx.Client | None,
        origin: str,
        api_key: str,
        session: str,
        group_ids: set[str],
        *,
        test_only: bool = True,
        is_blocked: Callable[[], bool] | None = None,
        image_hosts: tuple[str, ...] = (),
    ) -> None:
        super().__init__(client, origin, is_blocked)
        self.headers = {"X-Api-Key": api_key}
        self.session = session
        self.group_ids = group_ids
        self.test_only = test_only
        self.image_hosts = image_hosts

    def is_working(self) -> bool:
        try:
            session = self.preflight("GET", f"/api/sessions/{self.session}", headers=self.headers)
        except (httpx.HTTPError, ValueError):
            return False
        return isinstance(session, dict) and session.get("status") == "WORKING"

    def send(self, channel: ChannelTarget, message: OutgoingMessage) -> DeliveryResult:
        target = channel.external_id
        if (
            channel.type != "whatsapp_group"
            or target not in self.group_ids
            or not _WAHA_ID.fullmatch(target)
            or message.data_origin != "real"
        ):
            return DeliveryResult(False, error="grupo WhatsApp não autorizado")
        try:
            session = self.preflight("GET", f"/api/sessions/{self.session}", headers=self.headers)
            if not isinstance(session, dict) or session.get("status") != "WORKING":
                return DeliveryResult(False, retryable=True, error="sessão WAHA desconectada")
            me = session.get("me")
            identities = {me.get("id"), me.get("lid")} - {None} if isinstance(me, dict) else set()
            participants = self.preflight(
                "GET", f"/api/{self.session}/groups/{target}/participants/v2", headers=self.headers
            )
        except (httpx.HTTPError, ValueError):
            return DeliveryResult(False, retryable=True, error="consulta ao WAHA falhou")
        if not isinstance(participants, list) or not any(
            isinstance(member, dict)
            and member.get("id") in identities
            and member.get("role") in ("admin", "superadmin")
            for member in participants
        ):
            return DeliveryResult(False, error="sessão WAHA sem permissão de admin no grupo")
        link_problem = self.link_problem(message)
        if link_problem is not None:
            return link_problem
        text = ("[TESTE]\n" if self.test_only else "") + message.text
        image = download_image(message.image_url, self.image_hosts)
        payload = {"session": self.session, "chatId": target}
        if image is None:
            path = "/api/sendText"
            payload.update(text=text, linkPreview=False)
        else:
            path = "/api/sendImage"
            payload.update(
                caption=text,
                file={
                    "mimetype": image.content_type,
                    "filename": image.name,
                    "data": b64encode(image.content).decode("ascii"),
                },
            )
        response = self.send_request(path, headers=self.headers, json=payload)
        if response.status_code in (400, 401, 403, 404, 422):
            return DeliveryResult(False, error=f"WAHA HTTP {response.status_code}")
        if not response.is_success:
            raise UncertainDelivery("entrega incerta")
        data = self.send_data(response)
        message_id = data.get("id")
        if isinstance(message_id, str) and message_id:
            return DeliveryResult(True, message_id, sent_text=text)
        raise UncertainDelivery("entrega incerta")
