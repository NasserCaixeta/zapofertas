"""Contrato de envio e publishers da fase 5."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol
from uuid import uuid4

import structlog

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


@dataclass(frozen=True)
class DeliveryResult:
    ok: bool
    external_message_id: str | None = None
    retryable: bool = False
    error: str | None = None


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
        return DeliveryResult(
            False, error=f"publisher {self.channel_type} não implementado (fase 6)"
        )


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


def build_publisher_registry() -> PublisherRegistry:
    return PublisherRegistry(
        {channel: RefusingPublisher(channel) for channel in ("whatsapp_group", "telegram_channel")}
    )
