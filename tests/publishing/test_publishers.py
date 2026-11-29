from app.publishing.publishers import (
    ChannelTarget,
    DryRunPublisher,
    OutgoingMessage,
    build_publisher_registry,
)


def test_registry_forces_dry_run():
    registry = build_publisher_registry()
    assert isinstance(registry.resolve("whatsapp_group", dry_run=True), DryRunPublisher)
    assert registry.resolve("dry_run", dry_run=False) is registry.resolve(
        "telegram_channel", dry_run=True
    )


def test_real_channel_refuses_until_registered():
    registry = build_publisher_registry()
    channel = ChannelTarget(1, "whatsapp_group", "private", "Teste")
    message = OutgoingMessage(2, "key", "Texto", None, "https://example.org", "real")
    result = registry.resolve("whatsapp_group", dry_run=False).send(channel, message)
    assert not result.ok and not result.retryable

    publisher = DryRunPublisher()
    registry.register("whatsapp_group", publisher)
    result = registry.resolve("whatsapp_group", dry_run=False).send(channel, message)
    assert result.ok
    assert result.external_message_id.startswith("dryrun-2-")
    assert publisher.sent == [(channel, message)]
