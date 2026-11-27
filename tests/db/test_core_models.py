from decimal import Decimal

import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from app.catalog.models import Product, ProductIdentifier
from app.core.models_base import utcnow
from app.discovery.models import CollectionRun, IntegrationError
from app.pricing.models import PriceSnapshot
from tests.db.conftest import mk_listing


def test_listing_unique_per_marketplace(db_session, shopee, aliexpress):
    db_session.add_all([mk_listing(shopee, "123"), mk_listing(aliexpress, "123")])
    db_session.flush()  # ok
    db_session.add(mk_listing(shopee, "123"))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_identifier_unique_across_products(db_session):
    p1 = Product(canonical_name="RTX 4070 Super Asus Dual")
    p2 = Product(canonical_name="RTX 4070 Super Asus Dual OC")
    p1.identifiers.append(ProductIdentifier(type="ean", value="7891234567890"))
    db_session.add_all([p1, p2])
    db_session.flush()
    p2.identifiers.append(ProductIdentifier(type="ean", value="7891234567890"))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_snapshot_money_roundtrips_as_decimal(db_session, listing):
    snap = PriceSnapshot(
        listing=listing,
        price=Decimal("1299.90"),
        currency="BRL",
        available=True,
        source="mock",
        data_origin="mock",
        observed_at=utcnow(),
    )
    db_session.add(snap)
    db_session.flush()
    db_session.refresh(snap)
    assert snap.price == Decimal("1299.90")
    assert isinstance(snap.price, Decimal)
    assert snap.observed_at.tzinfo is not None


def test_invalid_data_origin_rejected_by_enum(db_session, shopee):
    db_session.add(mk_listing(shopee, "x", data_origin="fake"))
    with pytest.raises(Exception, match="data_origin"):
        db_session.flush()


def test_collection_run_and_integration_error(db_session, shopee):
    run = CollectionRun(marketplace=shopee, kind="discover", status="running", data_origin="mock")
    db_session.add(run)
    db_session.flush()
    err = IntegrationError(
        marketplace=shopee,
        collection_run=run,
        operation="discover",
        error_type="UpstreamError",
        message="503",
        http_status=503,
        retryable=True,
    )
    db_session.add(err)
    db_session.flush()
    db_session.refresh(run)
    db_session.refresh(err)
    assert run.items_seen == 0 and run.started_at.tzinfo is not None
    assert err.context == {} and err.occurred_at is not None


def test_snapshot_index_is_desc(db_session):
    indexdef = db_session.scalar(
        text(
            "SELECT indexdef FROM pg_indexes WHERE tablename = 'price_snapshot' "
            "AND indexdef LIKE '%observed_at%'"
        )
    )
    assert indexdef is not None and "observed_at DESC" in indexdef


def test_alembic_downgrade_base_and_upgrade_again(alembic_runner, db_engine):
    alembic_runner.downgrade("base")
    with db_engine.connect() as conn:
        assert set(inspect(conn).get_table_names()) <= {"alembic_version"}
        assert (
            conn.scalar(
                select(text("count(*)"))
                .select_from(text("pg_type t"))
                .where(text("t.typname = 'data_origin'"))
            )
            == 0
        )
    alembic_runner.upgrade("head")
    with db_engine.connect() as conn:
        assert "listing" in inspect(conn).get_table_names()
