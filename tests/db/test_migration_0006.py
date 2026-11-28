"""Migration 0006: deal.evaluated_at e views de métricas da curadoria."""

from sqlalchemy import inspect

VIEWS = {"deal_decision_daily", "deal_reason_daily"}


def test_0006_objects_exist(db_engine):
    insp = inspect(db_engine)
    assert "evaluated_at" in {c["name"] for c in insp.get_columns("deal")}
    assert "ix_deal_evaluated_at" in {i["name"] for i in insp.get_indexes("deal")}
    assert set(insp.get_view_names()) >= VIEWS


def test_0006_downgrade_and_upgrade(alembic_runner, db_engine):
    alembic_runner.downgrade("0005")
    insp = inspect(db_engine)
    assert "evaluated_at" not in {c["name"] for c in insp.get_columns("deal")}
    assert not set(insp.get_view_names()) & VIEWS
    alembic_runner.upgrade("head")
    insp = inspect(db_engine)
    assert "evaluated_at" in {c["name"] for c in insp.get_columns("deal")}
    assert set(insp.get_view_names()) >= VIEWS
