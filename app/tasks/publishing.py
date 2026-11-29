"""Enfileiramento, despacho e recuperação periódicos."""

from functools import partial

from celery import shared_task

from app.core.locks import redis_lock
from app.core.models_base import utcnow
from app.publishing.config import load_publishing_config
from app.publishing.dispatcher import dispatch, reap
from app.publishing.killswitch import is_publishing_blocked
from app.publishing.outbox import enqueue
from app.publishing.publishers import build_publisher_registry
from app.tasks import deps

LOCK_TTLS = {"enqueue": 300, "dispatch": 120, "reap": 120}


@shared_task(name="publishing.enqueue")
def enqueue_task() -> dict:
    d = deps()
    with redis_lock(d.redis, "lock:publishing:enqueue", LOCK_TTLS["enqueue"]) as acquired:
        if not acquired:
            return {"status": "locked"}
        return enqueue(
            d.session_factory,
            registry=d.registry,
            cfg=load_publishing_config(d.settings.publishing_config_path),
            blocked=is_publishing_blocked(d.settings, d.redis),
            now=utcnow(),
        ).as_dict()


@shared_task(name="publishing.dispatch")
def dispatch_task() -> dict:
    d = deps()
    with redis_lock(d.redis, "lock:publishing:dispatch", LOCK_TTLS["dispatch"]) as acquired:
        if not acquired:
            return {"status": "locked"}
        blocked = partial(is_publishing_blocked, d.settings, d.redis)
        return dispatch(
            d.session_factory,
            publishers=build_publisher_registry(d.settings, is_blocked=blocked),
            cfg=load_publishing_config(d.settings.publishing_config_path),
            dry_run=d.settings.dry_run,
            is_blocked=blocked,
        ).as_dict()


@shared_task(name="publishing.reap")
def reap_task() -> dict[str, int | str]:
    d = deps()
    with redis_lock(d.redis, "lock:publishing:reap", LOCK_TTLS["reap"]) as acquired:
        if not acquired:
            return {"status": "locked"}
        return {
            "reaped": reap(
                d.session_factory,
                cfg=load_publishing_config(d.settings.publishing_config_path),
                now=utcnow(),
            )
        }


@shared_task(name="publishing.alerts")
def alerts_task() -> dict[str, int]:
    from app.publishing.alerts import send_operational_alerts

    return {"sent": send_operational_alerts(deps())}
