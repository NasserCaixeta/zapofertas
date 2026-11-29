"""Aplicação Celery (worker + beat). Tasks em `app/tasks/`, agenda em `app/tasks/schedule.py`."""

import uuid
from typing import Any

from celery import Celery
from celery.signals import before_task_publish, setup_logging, task_prerun

from app.core.config import get_settings
from app.core.logging import bind_correlation_id, configure_logging, correlation_id
from app.curation.config import load_scoring_config
from app.publishing.config import load_publishing_config
from app.tasks.schedule import build_beat_schedule, build_task_annotations

_settings = get_settings()
# Config de curadoria inválida impede o worker/beat de subir (ScoringConfigError).
load_scoring_config(_settings.scoring_config_path)
# Idem para a config de publicação (PublishingConfigError).
load_publishing_config(_settings.publishing_config_path)

celery_app = Celery(
    "zapofertas",
    broker=str(_settings.redis_url),
    include=["app.tasks.discovery", "app.tasks.maintenance", "app.tasks.publishing"],
)
celery_app.conf.update(
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    broker_connection_retry_on_startup=True,
    beat_schedule=build_beat_schedule(_settings),
    task_annotations=build_task_annotations(_settings),
)


@setup_logging.connect
def _setup_logging(**_kwargs: Any) -> None:
    configure_logging(_settings.log_level)


@before_task_publish.connect
def _inject_correlation_id(headers: dict[str, Any] | None = None, **_kwargs: Any) -> None:
    """Copia o correlation_id do contexto atual para o header da task.

    Sem contexto, gera um id por publicação sem fixá-lo no contexto do publicador.
    """
    if headers is not None:
        headers["correlation_id"] = correlation_id.get() or uuid.uuid4().hex


@task_prerun.connect
def _restore_correlation_id(task: Any = None, **_kwargs: Any) -> None:
    """Restaura o correlation_id a partir do header (ou gera um novo)."""
    value = getattr(getattr(task, "request", None), "correlation_id", None)
    bind_correlation_id(value)
