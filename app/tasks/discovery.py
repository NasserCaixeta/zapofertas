"""Tasks de descoberta e watchlist."""

from typing import Any

import structlog
from celery import shared_task

from app.core.locks import redis_lock
from app.discovery.service import DISCOVER_CAPABILITIES, active_categories, discover_category
from app.discovery.watchlist import refresh_watchlist
from app.tasks import deps

log = structlog.get_logger(__name__)


@shared_task(name="discovery.category")
def discover_category_task(marketplace: str, category_slug: str) -> dict[str, Any]:
    d = deps()
    base = {"marketplace": marketplace, "category": category_slug}
    connector = d.registry.get(marketplace)
    if connector is None:
        return {**base, "status": "skipped", "reason": "marketplace fora do registry"}
    with d.session_factory() as session:
        category = next((c for c in active_categories(session) if c.slug == category_slug), None)
    if category is None:
        return {**base, "status": "skipped", "reason": "categoria inexistente ou inativa"}

    key = f"lock:discover:{marketplace}:{category_slug}"
    with redis_lock(d.redis, key, d.settings.discovery_lock_ttl_s) as acquired:
        if not acquired:
            log.info("discovery_locked", **base)
            return {**base, "status": "locked"}
        return discover_category(
            d.session_factory,
            connector,
            category,
            pricing=d.pricing,
            limit=d.settings.discovery_limit_per_category,
            curation=d.curation,
        ).as_dict()


@shared_task(name="discovery.dispatch")
def dispatch() -> int:
    """Fan-out: uma task por (marketplace com discover/search, categoria ativa)."""
    d = deps()
    with d.session_factory() as session:
        categories = active_categories(session)
    expires = d.settings.discovery_interval_minutes * 60
    sent = 0
    for code, connector in sorted(d.registry.items()):
        if not connector.capabilities & DISCOVER_CAPABILITIES:
            continue
        for category in categories:
            discover_category_task.apply_async(args=[code, category.slug], expires=expires)
            sent += 1
    log.info("discovery_dispatched", tasks=sent)
    return sent


@shared_task(name="discovery.watchlist")
def refresh_watchlist_task() -> list[dict[str, Any]]:
    d = deps()
    with redis_lock(d.redis, "lock:watchlist", d.settings.watchlist_lock_ttl_s) as acquired:
        if not acquired:
            log.info("watchlist_locked")
            return [{"status": "locked"}]
        summaries = refresh_watchlist(
            d.session_factory, d.registry, pricing=d.pricing, curation=d.curation
        )
    return [s.as_dict() for s in summaries]
