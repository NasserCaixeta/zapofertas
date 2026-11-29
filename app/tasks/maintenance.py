"""Tasks de retenção e recuperação de coletas abandonadas."""

from datetime import datetime, timedelta

import structlog
from celery import shared_task
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.locks import redis_lock
from app.core.models_base import utcnow
from app.discovery.models import CollectionRun, IntegrationError
from app.pricing.retention import apply_retention
from app.tasks import deps

log = structlog.get_logger(__name__)

RETENTION_LOCK_TTL_S = 3600
COLLECTION_REAP_LOCK_TTL_S = 120
_COLLECTION_REAP_BATCH = 200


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


def reap_collection_runs(session: Session, *, cutoff: datetime, now: datetime) -> int:
    runs = list(
        session.scalars(
            select(CollectionRun)
            .where(CollectionRun.status == "running", CollectionRun.started_at < cutoff)
            .order_by(CollectionRun.started_at, CollectionRun.id)
            .limit(_COLLECTION_REAP_BATCH)
            .with_for_update(skip_locked=True)
        )
    )
    for run in runs:
        run.status = "failed"
        run.finished_at = now
        run.error_count += 1
        session.add(
            IntegrationError(
                marketplace_id=run.marketplace_id,
                collection_run_id=run.id,
                occurred_at=now,
                operation=run.kind,
                error_type="collection_run_abandoned",
                message="Coleta ultrapassou o prazo de recuperação.",
                retryable=False,
            )
        )
    session.flush()
    return len(runs)


@shared_task(name="maintenance.reap_collection_runs")
def reap_collection_runs_task() -> dict[str, int | str]:
    d = deps()
    with redis_lock(d.redis, "lock:collection-reap", COLLECTION_REAP_LOCK_TTL_S) as acquired:
        if not acquired:
            return {"status": "locked"}
        now = utcnow()
        max_ttl = max(d.settings.discovery_lock_ttl_s, d.settings.watchlist_lock_ttl_s)
        cutoff = now - timedelta(seconds=max_ttl, minutes=5)
        with d.session_factory() as session, session.begin():
            reaped = reap_collection_runs(session, cutoff=cutoff, now=now)
    if reaped:
        log.warning("collection_runs_reaped", count=reaped)
    return {"reaped": reaped}
