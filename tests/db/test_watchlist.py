"""Watchlist: re-consulta via get_item() por intervalo (Postgres real)."""

from datetime import timedelta

from sqlalchemy import func, select

from app.catalog.normalize import normalize_listing
from app.connectors.base import Capability
from app.connectors.mock import ShopeeMock
from app.core.models_base import utcnow
from app.discovery.models import CollectionRun, IntegrationError, WatchlistItem
from app.discovery.watchlist import due_watchlist, refresh_watchlist
from app.pricing.models import PriceSnapshot
from tests.db.conftest import mk_listing
from tests.db.test_discovery_service import GPU, PRICING


def _seed_listing(db_session, marketplace, hours_ago: float, index: int = 0):
    raw = ShopeeMock().discover(GPU, 10)[index]
    result = normalize_listing(
        db_session,
        raw,
        marketplace_id=marketplace.id,
        pricing=PRICING,
        now=utcnow() - timedelta(hours=hours_ago),
    )
    return result.listing_id


def _watch(db_session, listing_id, interval=120, active=True):
    item = WatchlistItem(listing_id=listing_id, interval_minutes=interval, active=active)
    db_session.add(item)
    db_session.flush()
    return item


def _snapshots(db_session, listing_id):
    return db_session.scalar(
        select(func.count())
        .select_from(PriceSnapshot)
        .where(PriceSnapshot.listing_id == listing_id)
    )


def test_due_respects_interval(db_session, shopee):
    stale = _watch(db_session, _seed_listing(db_session, shopee, hours_ago=3, index=0))
    _watch(db_session, _seed_listing(db_session, shopee, hours_ago=1, index=1))
    _watch(db_session, _seed_listing(db_session, shopee, hours_ago=5, index=2), active=False)
    fresh_custom = _watch(db_session, _seed_listing(db_session, shopee, hours_ago=1, index=3), 30)
    never = mk_listing(shopee, "sem-snapshot")
    db_session.add(never)
    db_session.flush()
    no_snap = _watch(db_session, never.id)
    due = due_watchlist(db_session, now=utcnow())
    assert {(item.id, code) for item, code in due} == {
        (stale.id, "shopee"),
        (fresh_custom.id, "shopee"),
        (no_snap.id, "shopee"),
    }


def test_refresh_appends_snapshot_for_due_items(db_session, session_factory, shopee):
    listing_id = _seed_listing(db_session, shopee, hours_ago=3)
    _watch(db_session, listing_id)
    [summary] = refresh_watchlist(session_factory, {"shopee": ShopeeMock()}, pricing=PRICING)
    assert (summary.kind, summary.status, summary.items_seen, summary.items_new) == (
        "watchlist",
        "succeeded",
        1,
        0,
    )
    assert _snapshots(db_session, listing_id) == 2
    run = db_session.get(CollectionRun, summary.run_id)
    db_session.refresh(run)
    assert run.kind == "watchlist" and run.category_id is None and run.status == "succeeded"


def test_not_due_item_untouched(db_session, session_factory, shopee):
    listing_id = _seed_listing(db_session, shopee, hours_ago=1)
    _watch(db_session, listing_id)
    assert refresh_watchlist(session_factory, {"shopee": ShopeeMock()}, pricing=PRICING) == []
    assert _snapshots(db_session, listing_id) == 1


def test_missing_item_logged_not_deactivated(db_session, session_factory, shopee):
    gone = mk_listing(shopee, "nao-existe-mais")
    db_session.add(gone)
    db_session.flush()
    item = _watch(db_session, gone.id)
    [summary] = refresh_watchlist(session_factory, {"shopee": ShopeeMock()}, pricing=PRICING)
    assert summary.status == "succeeded" and summary.items_seen == 1
    db_session.refresh(item)
    assert item.active is True and _snapshots(db_session, gone.id) == 0


class _NoGetItem:
    marketplace = "shopee"
    data_origin = "mock"
    capabilities = frozenset({Capability.DISCOVER_DEALS})


class _Exploding(_NoGetItem):
    capabilities = frozenset({Capability.GET_ITEM})

    def get_item(self, external_id):
        raise RuntimeError("boom")


def test_marketplace_without_get_item_skipped(db_session, session_factory, shopee):
    _watch(db_session, _seed_listing(db_session, shopee, hours_ago=3))
    [summary] = refresh_watchlist(session_factory, {"shopee": _NoGetItem()}, pricing=PRICING)
    assert summary.status == "skipped" and summary.run_id is None


def test_marketplace_not_in_registry_skipped(db_session, session_factory, shopee):
    _watch(db_session, _seed_listing(db_session, shopee, hours_ago=3))
    [summary] = refresh_watchlist(session_factory, {}, pricing=PRICING)
    assert summary.status == "skipped"


def test_get_item_error_recorded(db_session, session_factory, shopee):
    _watch(db_session, _seed_listing(db_session, shopee, hours_ago=3))
    [summary] = refresh_watchlist(session_factory, {"shopee": _Exploding()}, pricing=PRICING)
    assert summary.status == "failed" and summary.error_count == 1
    err = db_session.scalars(select(IntegrationError)).one()
    assert err.operation == "get_item" and err.collection_run_id == summary.run_id
