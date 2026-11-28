"""Retenção de payload bruto e snapshots por marketplace (Postgres real)."""

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.core.models_base import utcnow
from app.curation.models import Deal
from app.pricing.models import PriceSnapshot, RetentionPolicy
from app.pricing.retention import apply_retention
from tests.db.conftest import mk_listing, mk_marketplace

NOW = utcnow()


def _snap(db_session, listing, days_ago, raw=True):
    snap = PriceSnapshot(
        listing_id=listing.id,
        observed_at=NOW - timedelta(days=days_ago),
        price=Decimal("100.00"),
        available=True,
        source="mock",
        data_origin="mock",
        raw={"x": "1"} if raw else None,
    )
    db_session.add(snap)
    db_session.flush()
    return snap


@pytest.fixture
def policy(db_session, shopee, listing):
    db_session.add(RetentionPolicy(marketplace_id=shopee.id, raw_payload_days=7, snapshot_days=365))
    db_session.flush()


def _ids(db_session, *where):
    return set(db_session.scalars(select(PriceSnapshot.id).where(*where)))


def test_raw_cleared_after_raw_days(db_session, policy, listing):
    old = _snap(db_session, listing, 8)
    recent = _snap(db_session, listing, 6)
    result = apply_retention(db_session, now=NOW)
    assert result.raw_cleared == 1
    assert _ids(db_session, PriceSnapshot.raw.is_(None)) == {old.id}  # SQL NULL, não JSON null
    assert recent.id in _ids(db_session, PriceSnapshot.raw.is_not(None))
    assert apply_retention(db_session, now=NOW).raw_cleared == 0  # idempotente


def test_old_snapshots_deleted_recent_kept(db_session, policy, listing):
    old = _snap(db_session, listing, 366)
    recent = _snap(db_session, listing, 364)
    result = apply_retention(db_session, now=NOW)
    assert result.snapshots_deleted == 1
    remaining = _ids(db_session)
    assert old.id not in remaining and recent.id in remaining


def test_snapshot_referenced_by_deal_preserved(db_session, policy, listing):
    old = _snap(db_session, listing, 400)
    db_session.add(
        Deal(snapshot_id=old.id, listing_id=listing.id, status="published", data_origin="mock")
    )
    db_session.flush()
    result = apply_retention(db_session, now=NOW)
    assert result.snapshots_deleted == 0 and old.id in _ids(db_session)
    assert old.id in _ids(db_session, PriceSnapshot.raw.is_(None))  # raw é zerado mesmo assim


def test_policy_is_per_marketplace(db_session, policy, listing):
    amazon = mk_marketplace("amazon")
    db_session.add(amazon)
    db_session.flush()
    db_session.add(RetentionPolicy(marketplace_id=amazon.id, raw_payload_days=1, snapshot_days=1))
    amz_listing = mk_listing(amazon, "B0AMZ")
    db_session.add(amz_listing)
    db_session.flush()
    amz_old = _snap(db_session, amz_listing, 2)
    shopee_same_age = _snap(db_session, listing, 2)
    apply_retention(db_session, now=NOW)
    remaining = _ids(db_session)
    assert amz_old.id not in remaining and shopee_same_age.id in remaining


def test_marketplace_without_policy_untouched(db_session, listing):
    old = _snap(db_session, listing, 1000)
    assert apply_retention(db_session, now=NOW).snapshots_deleted == 0
    assert db_session.scalar(select(func.count()).select_from(PriceSnapshot)) == 1
    assert old.id in _ids(db_session, PriceSnapshot.raw.is_not(None))
