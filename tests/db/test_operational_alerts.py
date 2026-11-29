from fakeredis import FakeRedis

from app.core.config import Settings
from app.discovery.models import IntegrationError
from app.publishing import alerts
from app.publishing.publishers import DeliveryResult
from app.tasks import TaskDeps
from tests.db.publishing_helpers import NOW


def test_alerts_summarize_and_deduplicate_without_leaking_payload(
    db_session, session_factory, shopee, base_env, monkeypatch
):
    db_session.add(
        IntegrationError(
            marketplace_id=shopee.id,
            operation="discover",
            error_type="upstream",
            message="conteúdo bruto do provedor",
            retryable=True,
            occurred_at=NOW,
        )
    )
    db_session.flush()
    settings = Settings(
        telegram_bot_token="111:test", telegram_alert_chat_id="123", kill_switch=True
    )
    dependencies = TaskDeps(settings, session_factory, {}, FakeRedis(), None)
    sent = []

    def send(_publisher, chat_id, text):
        sent.append((chat_id, text))
        return DeliveryResult(True, "1")

    monkeypatch.setattr(alerts, "utcnow", lambda: NOW)
    monkeypatch.setattr(alerts.TelegramPublisher, "send_text", send)
    assert alerts.send_operational_alerts(dependencies) == 2
    assert alerts.send_operational_alerts(dependencies) == 0
    assert all(chat == "123" and "conteúdo bruto" not in text for chat, text in sent)
    assert any("shopee:" in text for _, text in sent)
    assert any("Kill switch" in text for _, text in sent)
