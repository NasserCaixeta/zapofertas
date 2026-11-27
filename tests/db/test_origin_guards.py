"""Consistência de origem (mock × real) garantida pelo banco (migration 0003)."""

from decimal import Decimal

import pytest
from sqlalchemy.exc import DBAPIError

from app.core.models_base import utcnow
from app.curation.models import Deal
from app.pricing.models import PriceSnapshot
from tests.db.conftest import mk_listing


def _snapshot(listing, origin: str) -> PriceSnapshot:
    return PriceSnapshot(
        listing=listing,
        price=Decimal("100.00"),
        available=True,
        source="mock" if origin == "mock" else "api",
        data_origin=origin,
        observed_at=utcnow(),
    )


def test_real_deal_over_mock_listing_and_snapshot_is_rejected(db_session, listing):
    snap = _snapshot(listing, "mock")
    db_session.add(snap)
    db_session.flush()
    db_session.add(Deal(snapshot=snap, listing=listing, status="approved", data_origin="real"))
    with pytest.raises(DBAPIError, match="deal data_origin must match"):
        db_session.flush()


def test_deal_listing_must_match_snapshot_listing(db_session, shopee, listing):
    other = mk_listing(shopee, "outro")
    snap = _snapshot(listing, "mock")
    db_session.add_all([other, snap])
    db_session.flush()
    db_session.add(Deal(snapshot=snap, listing=other, status="candidate", data_origin="mock"))
    with pytest.raises(DBAPIError, match="deal listing must match snapshot listing"):
        db_session.flush()


def test_deal_update_to_real_is_rejected(db_session, listing):
    snap = _snapshot(listing, "mock")
    deal = Deal(snapshot=snap, listing=listing, status="candidate", data_origin="mock")
    db_session.add(deal)
    db_session.flush()
    deal.data_origin = "real"
    with pytest.raises(DBAPIError, match="deal data_origin must match"):
        db_session.flush()


def test_real_snapshot_on_mock_listing_is_rejected(db_session, listing):
    db_session.add(_snapshot(listing, "real"))
    with pytest.raises(DBAPIError, match="snapshot data_origin must match listing"):
        db_session.flush()


def test_consistent_real_chain_is_allowed(db_session, shopee):
    real_listing = mk_listing(shopee, "real-ok", data_origin="real")
    snap = _snapshot(real_listing, "real")
    db_session.add(
        Deal(snapshot=snap, listing=real_listing, status="candidate", data_origin="real")
    )
    db_session.flush()
