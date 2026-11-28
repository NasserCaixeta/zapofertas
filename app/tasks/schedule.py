"""Agenda do Celery Beat (design §13), configurável por env."""

from datetime import timedelta
from typing import Any

from celery.schedules import crontab

from app.core.config import Settings


def build_beat_schedule(settings: Settings) -> dict[str, dict[str, Any]]:
    discovery = timedelta(minutes=settings.discovery_interval_minutes)
    watchlist = timedelta(minutes=settings.watchlist_interval_minutes)
    return {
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
