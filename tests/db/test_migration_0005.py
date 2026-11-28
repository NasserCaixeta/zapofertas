"""Migration 0005: CHECKs de cupom e índice em collection_run.category_id."""

from decimal import Decimal

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import DBAPIError

from app.curation.models import Coupon


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("discount_pct", "150"),
        ("discount_pct", "-1"),
        ("discount_value", "-1"),
        ("min_order", "-1"),
    ],
)
def test_coupon_checks_reject_invalid(db_session, shopee, field, value):
    db_session.add(
        Coupon(marketplace_id=shopee.id, code="X", data_origin="mock", **{field: Decimal(value)})
    )
    with pytest.raises(DBAPIError, match="ck_coupon_"):
        db_session.flush()


def test_coupon_boundaries_accepted(db_session, shopee):
    db_session.add(
        Coupon(
            marketplace_id=shopee.id,
            code="X",
            data_origin="mock",
            discount_pct=Decimal("100"),
            discount_value=Decimal("0"),
            min_order=Decimal("0"),
        )
    )
    db_session.flush()


def test_collection_run_category_index(db_session):
    names = {i["name"] for i in inspect(db_session.connection()).get_indexes("collection_run")}
    assert "ix_collection_run_category_id" in names


def test_0005_and_0004_downgrade_and_upgrade(alembic_runner, db_engine):
    alembic_runner.downgrade("0004")
    insp = inspect(db_engine)
    assert "ix_collection_run_category_id" not in {
        i["name"] for i in insp.get_indexes("collection_run")
    }
    assert not [
        c for c in insp.get_check_constraints("coupon") if c["name"].startswith("ck_coupon_d")
    ]
    alembic_runner.downgrade("0003")
    assert "category_id" not in {
        c["name"] for c in inspect(db_engine).get_columns("collection_run")
    }
    alembic_runner.upgrade("head")
    insp = inspect(db_engine)
    assert "category_id" in {c["name"] for c in insp.get_columns("collection_run")}
    assert "ix_collection_run_category_id" in {
        i["name"] for i in insp.get_indexes("collection_run")
    }
