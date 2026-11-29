"""Contrato de envio e publishers da fase 5."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol
from uuid import uuid4

import structlog

if TYPE_CHECKING:
    from app.core.config import Settings

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class ChannelTarget:
    id: int
    type: str
    external_id: str
    name: str


@dataclass(frozen=True)
class OutgoingMessage:
    publication_id: int
    idempotency_key: str
    text: str
    image_url: str | None
    link_url: str
    data_origin: str
    affiliate_hosts: tuple[str, ...] = ()


@dataclass(frozen=True)
class DeliveryResult:
    ok: bool
    external_message_id: str | None = None
    retryable: bool = False
    error: str | None = None
    retry_after_s: int | None = None
    sent_text: str | None = None


class PublicationBlocked(RuntimeError):
    """O bloqueio foi acionado antes da chamada de entrega."""


class Publisher(Protocol):
    is_dry_run: bool

    def send(self, channel: ChannelTarget, message: OutgoingMessage) -> DeliveryResult:
        """Use retryable apenas quando houver certeza de que nada foi entregue."""
        ...


class DryRunPublisher:
    is_dry_run = True

    def __init__(self) -> None:
        self.sent: list[tuple[ChannelTarget, OutgoingMessage]] = []

    def send(self, channel: ChannelTarget, message: OutgoingMessage) -> DeliveryResult:
        log.info(
            "dry_run_message",
            channel_id=channel.id,
            channel=channel.name,
            publication_id=message.publication_id,
            text=message.text,
            image_url=message.image_url,
        )
        self.sent.append((channel, message))
        return DeliveryResult(True, f"dryrun-{message.publication_id}-{uuid4().hex[:12]}")


class RefusingPublisher:
    is_dry_run = False

    def __init__(self, channel_type: str) -> None:
        self.channel_type = channel_type

    def send(self, channel: ChannelTarget, message: OutgoingMessage) -> DeliveryResult:
        return DeliveryResult(False, error=f"publisher {self.channel_type} não configurado")


class PublisherRegistry:
    def __init__(
        self,
        publishers: Mapping[str, Publisher] | None = None,
        dry_run: Publisher | None = None,
    ) -> None:
        self._publishers = dict(publishers or {})
        self._dry_run = dry_run if dry_run is not None else DryRunPublisher()

    def register(self, channel_type: str, publisher: Publisher) -> None:
        self._publishers[channel_type] = publisher

    def resolve(self, channel_type: str, *, dry_run: bool) -> Publisher:
        if dry_run or channel_type == "dry_run":
            return self._dry_run
        publisher = self._publishers.get(channel_type)
        return publisher if publisher is not None else RefusingPublisher(channel_type)


def build_publisher_registry(
    settings: "Settings | None" = None, *, is_blocked: Callable[[], bool] | None = None
) -> PublisherRegistry:
    from app.publishing.gateways import TelegramPublisher, WahaPublisher

    registry = PublisherRegistry(
        {channel: RefusingPublisher(channel) for channel in ("whatsapp_group", "telegram_channel")}
    )
    if settings is None or settings.dry_run or settings.shadow_mode:
        return registry
    if settings.telegram_bot_token and settings.telegram_channel_ids:
        registry.register(
            "telegram_channel",
            TelegramPublisher(
                None,
                settings.telegram_bot_token.get_secret_value(),
                set(settings.telegram_channel_ids),
                test_only=settings.live_test_only,
                is_blocked=is_blocked,
                image_hosts=tuple(settings.publishing_image_hosts),
            ),
        )
    if settings.waha_url and settings.waha_api_key and settings.waha_group_ids:
        registry.register(
            "whatsapp_group",
            WahaPublisher(
                None,
                str(settings.waha_url),
                settings.waha_api_key.get_secret_value(),
                settings.waha_session,
                set(settings.waha_group_ids),
                test_only=settings.live_test_only,
                is_blocked=is_blocked,
                image_hosts=tuple(settings.publishing_image_hosts),
            ),
        )
    return registry
