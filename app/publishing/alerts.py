"""Alertas operacionais com deduplicação por janela."""

from datetime import timedelta

import structlog
from sqlalchemy import func, select

from app.catalog.models import Marketplace
from app.core.models_base import utcnow
from app.discovery.models import IntegrationError
from app.publishing.gateways import TelegramPublisher, UncertainDelivery, WahaPublisher
from app.publishing.killswitch import kill_switch_status
from app.tasks import TaskDeps

log = structlog.get_logger(__name__)
ALERT_WINDOW_S = 900


def send_operational_alerts(d: TaskDeps) -> int:
    settings = d.settings
    if not settings.telegram_alert_chat_id or not settings.telegram_bot_token:
        return 0
    with d.session_factory() as session:
        since = utcnow() - timedelta(seconds=ALERT_WINDOW_S)
        integration_errors = list(
            session.execute(
                select(Marketplace.code, func.count())
                .join(IntegrationError, IntegrationError.marketplace_id == Marketplace.id)
                .where(IntegrationError.occurred_at >= since)
                .group_by(Marketplace.code)
                .order_by(Marketplace.code)
            )
        )
    events = {
        f"integration:{market}": f"{market}: {count} erro(s) de integração nos últimos 15 minutos."
        for market, count in integration_errors
    }
    status = kill_switch_status(settings, d.redis)
    if status.active:
        events["kill-switch"] = "Kill switch de publicação ativo."
    if settings.waha_url and settings.waha_api_key:
        waha = WahaPublisher(
            None,
            str(settings.waha_url),
            settings.waha_api_key.get_secret_value(),
            settings.waha_session,
            set(),
        )
        if not waha.is_working():
            events["waha"] = "Sessão WAHA desconectada ou inacessível."

    telegram = TelegramPublisher(None, settings.telegram_bot_token.get_secret_value(), set())
    sent = 0
    for key, message in events.items():
        # Reserva antes do envio. Uma falha ambígua não gera alerta duplicado na janela.
        if not d.redis.set(f"zapofertas:alert:{key}", "1", nx=True, ex=ALERT_WINDOW_S):
            continue
        try:
            result = telegram.send_text(settings.telegram_alert_chat_id, f"ZapOfertas\n{message}")
        except UncertainDelivery:
            log.warning("operational_alert_unknown", kind=key)
            continue
        if result.ok:
            sent += 1
        else:
            log.warning("operational_alert_refused", kind=key)
    return sent
