"""I4: snapshot novo supera deals anteriores não terminais do mesmo listing."""

import threading
from datetime import timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import sessionmaker

from app.catalog.models import Marketplace
from app.core.models_base import Base
from app.curation.config import load_scoring_config
from app.curation.models import Deal
from app.curation.service import evaluate_snapshot
from tests.db.curation_helpers import NOW, mk_category, mk_history, mk_listing, mk_snapshot

CFG = load_scoring_config()


def evaluate(session, snap_id, now=NOW):
    return evaluate_snapshot(session, snap_id, config=CFG, now=now, app_env="production")


def deal_of(session, snap):
    return session.scalar(
        select(Deal).where(Deal.snapshot_id == snap.id).execution_options(populate_existing=True)
    )


@pytest.fixture
def listing(db_session, shopee):
    return mk_listing(db_session, shopee, mk_category(db_session))


def test_new_snapshot_supersedes_previous_approved_and_candidate(db_session, listing):
    mk_history(db_session, listing)
    old_approved = mk_snapshot(db_session, listing, "700.00", at=NOW - timedelta(minutes=20))
    old_candidate = mk_snapshot(db_session, listing, "700.00", at=NOW - timedelta(minutes=10))
    assert evaluate(db_session, old_approved.id).status == "approved"
    evaluate(db_session, old_candidate.id)
    db_session.execute(
        text("UPDATE deal SET status = 'candidate' WHERE snapshot_id = :s"),
        {"s": old_candidate.id},
    )
    new = mk_snapshot(db_session, listing, "700.00")

    decision = evaluate(db_session, new.id)

    assert decision.status == "approved"
    for snap in (old_approved, old_candidate):
        deal = deal_of(db_session, snap)
        assert deal.status == "expired"
        assert deal.rejection_reasons[-1] == "superseded"


def test_rejected_and_terminal_deals_are_not_touched(db_session, listing):
    rejected = mk_snapshot(
        db_session, listing, "1000.00", at=NOW - timedelta(minutes=20), available=False
    )
    published = mk_snapshot(db_session, listing, "1000.00", at=NOW - timedelta(minutes=10))
    assert evaluate(db_session, rejected.id).status == "rejected"
    evaluate(db_session, published.id)
    db_session.execute(
        text("UPDATE deal SET status = 'published' WHERE snapshot_id = :s"), {"s": published.id}
    )
    new = mk_snapshot(db_session, listing, "1000.00")

    evaluate(db_session, new.id)

    assert deal_of(db_session, rejected).status == "rejected"
    assert deal_of(db_session, rejected).rejection_reasons == ["unavailable"]
    assert deal_of(db_session, published).status == "published"


def test_review_deal_is_superseded(db_session, listing):
    old = mk_snapshot(db_session, listing, "1000.00", at=NOW - timedelta(minutes=10))
    assert evaluate(db_session, old.id).status == "review"
    evaluate(db_session, mk_snapshot(db_session, listing, "1000.00").id)
    deal = deal_of(db_session, old)
    assert deal.status == "expired" and deal.rejection_reasons[-1] == "superseded"


def test_older_snapshot_evaluated_late_is_born_superseded(db_session, listing):
    old = mk_snapshot(db_session, listing, "1000.00", at=NOW - timedelta(minutes=10))
    new = mk_snapshot(db_session, listing, "1000.00")
    evaluate(db_session, new.id)

    late = evaluate(db_session, old.id)

    assert late.status == "expired" and late.reasons[-1] == "superseded"
    assert deal_of(db_session, new).status == "review"


def test_reevaluating_latest_keeps_it_current(db_session, listing):
    old = mk_snapshot(db_session, listing, "1000.00", at=NOW - timedelta(minutes=10))
    new = mk_snapshot(db_session, listing, "1000.00")
    evaluate(db_session, old.id)
    evaluate(db_session, new.id)

    again = evaluate(db_session, new.id)

    assert again.status == "review" and "superseded" not in again.reasons
    assert deal_of(db_session, old).rejection_reasons.count("superseded") == 1


@pytest.fixture
def committed(db_engine):
    import app.models  # noqa: F401

    factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    yield factory
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    with db_engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))


def test_concurrent_evaluations_leave_one_current_deal(committed):
    with committed() as s:
        mkt = Marketplace(code="shopee", name="Shopee")
        s.add(mkt)
        s.flush()
        lst = mk_listing(s, mkt, mk_category(s))
        snaps = [
            mk_snapshot(s, lst, "1000.00", at=NOW - timedelta(minutes=5 - i)) for i in range(4)
        ]
        s.commit()
        ids = [snap.id for snap in snaps]

    barrier, errors = threading.Barrier(len(ids)), []

    def worker(snap_id):
        try:
            with committed() as session:
                barrier.wait(timeout=10)
                evaluate(session, snap_id)
                session.commit()
        except Exception as exc:  # pragma: no cover - falha do teste
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in reversed(ids)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    assert not errors
    with committed() as s:
        statuses = dict(s.execute(select(Deal.snapshot_id, Deal.status)).all())
    assert statuses[ids[-1]] == "review"
    assert all(statuses[i] == "expired" for i in ids[:-1])
