"""Agenda do Celery Beat (design §13), configurável por env."""

from datetime import timedelta
from typing import Any

from celery.schedules import crontab

from app.core.config import Settings


def build_beat_schedule(settings: Settings) -> dict[str, dict[str, Any]]:
    discovery = timedelta(minutes=settings.discovery_interval_minutes)
    watchlist = timedelta(minutes=settings.watchlist_interval_minutes)
    schedule = {
        "discovery-dispatch": {
            "task": "discovery.dispatch",
            "schedule": discovery,
            "options": {"expires": int(discovery.total_seconds())},
        },
        "watchlist-refresh": {
            "task": "discovery.watchlist",
            "schedule": watchlist,
            "options": {"expires": int(watchlist.total_seconds())},
        },
        "retention-daily": {
            "task": "maintenance.retention",
            "schedule": crontab(hour=settings.retention_hour_utc, minute=0),
        },
    }

    for action, interval in {
        "enqueue": settings.publishing_enqueue_interval_s,
        "dispatch": settings.publishing_dispatch_interval_s,
        "reap": settings.publishing_reap_interval_s,
    }.items():
        schedule[f"publishing-{action}"] = {
            "task": f"publishing.{action}",
            "schedule": timedelta(seconds=interval),
            "options": {"expires": interval},
        }
    schedule["collection-run-reaper"] = {
        "task": "maintenance.reap_collection_runs",
        "schedule": timedelta(minutes=10),
        "options": {"expires": 600},
    }
    if settings.telegram_alert_chat_id:
        schedule["operational-alerts"] = {
            "task": "publishing.alerts",
            "schedule": timedelta(minutes=5),
            "options": {"expires": 300},
        }
    return schedule


# Folgas abaixo do TTL do lock: a task é interrompida (soft → SoftTimeLimitExceeded,
# depois kill) antes de o lock expirar, para outro worker nunca rodar o mesmo trabalho
# em paralelo com uma execução ainda viva.
SOFT_LIMIT_MARGIN_S = 60
HARD_LIMIT_MARGIN_S = 30


def _limits(lock_ttl_s: int) -> dict[str, int]:
    return {
        "soft_time_limit": lock_ttl_s - SOFT_LIMIT_MARGIN_S,
        "time_limit": lock_ttl_s - HARD_LIMIT_MARGIN_S,
    }


def build_task_annotations(settings: Settings) -> dict[str, dict[str, int]]:
    from app.tasks.maintenance import COLLECTION_REAP_LOCK_TTL_S, RETENTION_LOCK_TTL_S
    from app.tasks.publishing import LOCK_TTLS

    return {
        "discovery.category": _limits(settings.discovery_lock_ttl_s),
        "discovery.watchlist": _limits(settings.watchlist_lock_ttl_s),
        "maintenance.retention": _limits(RETENTION_LOCK_TTL_S),
        "maintenance.reap_collection_runs": _limits(COLLECTION_REAP_LOCK_TTL_S),
        "publishing.alerts": {"soft_time_limit": 60, "time_limit": 90},
        **{f"publishing.{action}": _limits(ttl) for action, ttl in LOCK_TTLS.items()},
    }
