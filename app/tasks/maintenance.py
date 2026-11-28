"""Tasks de manutenção (retenção)."""

import structlog
from celery import shared_task

from app.core.locks import redis_lock
from app.core.models_base import utcnow
from app.pricing.retention import apply_retention
from app.tasks import deps

log = structlog.get_logger(__name__)

RETENTION_LOCK_TTL_S = 3600


@shared_task(name="maintenance.retention")
def retention() -> dict[str, int | str]:
    d = deps()
    with redis_lock(d.redis, "lock:retention", RETENTION_LOCK_TTL_S) as acquired:
        if not acquired:
            return {"status": "locked"}
        with d.session_factory() as session:
            result = apply_retention(session, now=utcnow())
            session.commit()
    return {"raw_cleared": result.raw_cleared, "snapshots_deleted": result.snapshots_deleted}
