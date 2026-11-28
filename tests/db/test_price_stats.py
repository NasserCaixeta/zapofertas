"""Estatísticas de histórico de preço por listing (Postgres real)."""

from datetime import timedelta
from decimal import Decimal

from app.core.models_base import utcnow
from app.pricing.models import PriceSnapshot
from app.pricing.stats import price_stats

NOW = utcnow()


def _snap(db_session, listing, days_ago, price, final=None, available=True):
    snap = PriceSnapshot(
        listing_id=listing.id,
        observed_at=NOW - timedelta(days=days_ago),
        price=Decimal(price),
        final_price=Decimal(final) if final else None,
        available=available,
        source="mock",
        data_origin="mock",
    )
    db_session.add(snap)
    db_session.flush()
    return snap


def test_no_history_returns_empty_stats(db_session, listing):
    stats = price_stats(db_session, listing.id, now=NOW)
    assert stats.listing_id == listing.id
    assert (stats.snapshot_count, stats.history_days) == (0, 0)
    assert stats.min_price is stats.median_30d is stats.median_90d is None
    assert stats.first_observed_at is stats.last_observed_at is None


def test_min_and_medians_with_history(db_session, listing):
    for days, price in [
        (100, "80.00"),
        (60, "120.00"),
        (20, "100.00"),
        (10, "110.00"),
        (1, "90.00"),
    ]:
        _snap(db_session, listing, days, price)
    stats = price_stats(db_session, listing.id, now=NOW)
    assert stats.snapshot_count == 5 and stats.history_days == 99
    assert stats.min_price == Decimal("80.00")
    assert stats.median_30d == Decimal("100.00")  # 100, 110, 90
    assert stats.median_90d == Decimal("105.00")  # 120, 100, 110, 90
    assert isinstance(stats.median_90d, Decimal)


def test_final_price_preferred_over_price(db_session, listing):
    _snap(db_session, listing, 1, "100.00", final="130.00")
    _snap(db_session, listing, 2, "120.00")
    stats = price_stats(db_session, listing.id, now=NOW)
    assert stats.min_price == Decimal("120.00") and stats.median_30d == Decimal("125.00")


def test_unavailable_snapshots_ignored(db_session, listing):
    _snap(db_session, listing, 1, "10.00", available=False)
    _snap(db_session, listing, 2, "100.00")
    stats = price_stats(db_session, listing.id, now=NOW)
    assert stats.snapshot_count == 1 and stats.min_price == Decimal("100.00")


def test_median_30d_none_when_only_old_points(db_session, listing):
    _snap(db_session, listing, 45, "100.00")
    stats = price_stats(db_session, listing.id, now=NOW)
    assert stats.median_30d is None and stats.median_90d == Decimal("100.00")


def test_until_excludes_current_snapshot(db_session, listing):
    _snap(db_session, listing, 5, "100.00")
    current = _snap(db_session, listing, 0, "50.00")
    stats = price_stats(db_session, listing.id, now=NOW, until=current.observed_at)
    assert stats.snapshot_count == 1 and stats.min_price == Decimal("100.00")


def test_median_even_count_is_mean_of_middle(db_session, listing):
    for days, price in [(1, "100.00"), (2, "101.00")]:
        _snap(db_session, listing, days, price)
    assert price_stats(db_session, listing.id, now=NOW).median_30d == Decimal("100.50")


def test_median_rounds_half_up(db_session, listing):
    for days, price in [(1, "100.00"), (2, "100.01")]:
        _snap(db_session, listing, days, price)
    assert price_stats(db_session, listing.id, now=NOW).median_30d == Decimal("100.01")
