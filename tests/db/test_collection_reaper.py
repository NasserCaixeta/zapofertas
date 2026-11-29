from datetime import timedelta

from app.core.models_base import utcnow
from app.discovery.models import CollectionRun, IntegrationError
from app.discovery.service import RunCounters, finish_run
from app.tasks.maintenance import reap_collection_runs


def test_reaper_only_closes_old_running_collection_runs(db_session, session_factory, shopee):
    now = utcnow()
    cutoff = now - timedelta(hours=2)

    def run(status, started_at):
        row = CollectionRun(
            marketplace_id=shopee.id,
            kind="category",
            data_origin="mock",
            status=status,
            started_at=started_at,
            finished_at=None if status == "running" else now,
        )
        db_session.add(row)
        return row

    stale = run("running", cutoff - timedelta(seconds=1))
    recent = run("running", cutoff)
    completed = run("succeeded", cutoff - timedelta(hours=1))
    db_session.flush()

    assert reap_collection_runs(db_session, cutoff=cutoff, now=now) == 1
    assert reap_collection_runs(db_session, cutoff=cutoff, now=now) == 0

    # Um worker que volta depois do prazo não sobrescreve o resultado da recuperação.
    finish_run(session_factory, stale.id, RunCounters(seen=3), "succeeded", now)
    db_session.expire_all()
    assert (stale.status, stale.finished_at, stale.error_count) == ("failed", now, 1)
    assert recent.status == "running"
    assert completed.status == "succeeded"
    error = db_session.query(IntegrationError).filter_by(collection_run_id=stale.id).one()
    assert error.error_type == "collection_run_abandoned"
    assert not error.retryable
