"""Serviço de discovery: CollectionRun, IntegrationError e isolamento (Postgres real)."""

from decimal import Decimal

import pytest
from sqlalchemy import func, inspect, select

from app.catalog.models import Category, Listing
from app.catalog.seed import CategorySpec
from app.connectors.base import Capability
from app.connectors.errors import UpstreamError
from app.connectors.mock import AliExpressMock, ShopeeMock
from app.connectors.registry import NotImplementedConnector
from app.discovery.errors import connector_error_hook
from app.discovery.models import CollectionRun, IntegrationError
from app.discovery.service import active_categories, discover_all, discover_category
from app.pricing.final_price import PricingConfig
from app.pricing.models import PriceSnapshot
from tests.db.test_normalize import mk_raw

PRICING = PricingConfig(
    usd_brl=Decimal("5.50"),
    reference_uf="SP",
    icms_rate=Decimal("0.18"),
    ii_threshold_usd=Decimal("50"),
    ii_rate_below=Decimal("0"),
    ii_rate_above=Decimal("0.60"),
    ii_deduction_usd=Decimal("20"),
)
GPU = CategorySpec(slug="placas-de-video", name="Placas de vídeo")


@pytest.fixture
def gpu_row(db_session) -> Category:
    cat = Category(slug="placas-de-video", name="Placas de vídeo", config={})
    db_session.add_all([cat, Category(slug="inativa", name="Inativa", active=False, config={})])
    db_session.flush()
    return cat


class Stub:
    marketplace = "shopee"
    data_origin = "mock"
    capabilities = frozenset({Capability.DISCOVER_DEALS, Capability.GET_ITEM})

    def __init__(self, items=None, exc=None, via_hook=False):
        self.items, self.exc, self.via_hook = items or [], exc, via_hook

    def discover(self, category, limit):
        if self.exc is not None:
            if self.via_hook:
                connector_error_hook(self.exc)
            raise self.exc
        return self.items[:limit]

    def get_item(self, external_id):
        return None

    def make_affiliate_link(self, canonical_url, sub_ids):
        raise NotImplementedError


def _run(session_factory, connector, category=GPU, limit=50):
    return discover_category(session_factory, connector, category, pricing=PRICING, limit=limit)


def _count(db_session, model, *where):
    return db_session.scalar(select(func.count()).select_from(model).where(*where))


def test_run_records_counts_and_succeeds(db_session, session_factory, shopee, gpu_row):
    summary = _run(session_factory, ShopeeMock())
    assert summary.status == "succeeded" and summary.items_seen == summary.items_new > 0
    run = db_session.get(CollectionRun, summary.run_id)
    db_session.refresh(run)
    assert run.status == "succeeded" and run.kind == "discover"
    assert run.category_id == gpu_row.id and run.data_origin == "mock"
    assert run.items_seen == summary.items_seen and run.finished_at is not None
    assert _count(db_session, PriceSnapshot, PriceSnapshot.collection_run_id == run.id) == (
        summary.items_seen
    )


def test_running_twice_does_not_duplicate_listings(db_session, session_factory, shopee, gpu_row):
    first = _run(session_factory, ShopeeMock())
    second = _run(session_factory, ShopeeMock())
    assert second.items_new == 0 and second.items_seen == first.items_seen
    assert _count(db_session, Listing) == first.items_seen
    assert _count(db_session, PriceSnapshot) == 2 * first.items_seen


def test_failing_marketplace_does_not_affect_others(
    db_session, session_factory, shopee, aliexpress, gpu_row
):
    failing = Stub(exc=UpstreamError("shopee", "discover", retryable=True, http_status=503))
    registry = {"shopee": failing, "aliexpress": AliExpressMock()}
    summaries = discover_all(session_factory, registry, pricing=PRICING, limit=50, categories=[GPU])
    by_mkt = {s.marketplace: s for s in summaries}
    assert by_mkt["shopee"].status == "failed" and by_mkt["shopee"].error_count == 1
    assert by_mkt["aliexpress"].status == "succeeded" and by_mkt["aliexpress"].items_new > 0
    err = db_session.scalars(select(IntegrationError)).one()
    assert (err.operation, err.error_type, err.http_status, err.retryable) == (
        "discover",
        "UpstreamError",
        503,
        True,
    )
    assert err.collection_run_id == by_mkt["shopee"].run_id
    assert err.context["category"] == "placas-de-video"


def test_unexpected_exception_marks_failed_with_error_row(
    db_session, session_factory, shopee, gpu_row
):
    summary = _run(session_factory, Stub(exc=RuntimeError("bug")))
    run = db_session.get(CollectionRun, summary.run_id)
    db_session.refresh(run)
    assert run.status == "failed" and run.error_count == 1 and run.finished_at is not None
    err = db_session.scalars(select(IntegrationError)).one()
    assert err.error_type == "RuntimeError" and err.retryable is False


def test_bad_item_gives_partial(db_session, session_factory, shopee, gpu_row):
    good = mk_raw(external_id="ok")
    bad = mk_raw(external_id="bad", data_origin="real")  # origem diverge do conector mock
    summary = _run(session_factory, Stub(items=[good, bad]))
    assert (summary.status, summary.items_seen, summary.items_new, summary.error_count) == (
        "partial",
        2,
        1,
        1,
    )
    err = db_session.scalars(select(IntegrationError)).one()
    assert err.operation == "normalize" and err.context["external_id"] == "bad"


def test_all_items_failing_is_failed(db_session, session_factory, shopee, gpu_row):
    summary = _run(session_factory, Stub(items=[mk_raw(currency="EUR")]))
    assert summary.status == "failed" and summary.error_count == 1


def test_connector_without_discover_capability_is_skipped(db_session, session_factory, shopee):
    summary = _run(session_factory, NotImplementedConnector("shopee"))
    assert summary.status == "skipped" and summary.run_id is None
    assert _count(db_session, CollectionRun) == 0


def test_marketplace_not_seeded_fails_without_run(db_session, session_factory):
    summary = _run(session_factory, ShopeeMock())
    assert summary.status == "failed" and summary.run_id is None


def test_error_hook_records_once(db_session, session_factory, shopee, gpu_row):
    exc = UpstreamError("shopee", "discover", retryable=False, http_status=400)
    summary = _run(session_factory, Stub(exc=exc, via_hook=True))
    assert summary.status == "failed" and summary.error_count == 1
    assert _count(db_session, IntegrationError) == 1


def test_active_categories_reads_db(db_session, gpu_row):
    assert [c.slug for c in active_categories(db_session)] == ["placas-de-video"]


def test_discover_all_uses_active_categories(db_session, session_factory, shopee, gpu_row):
    summaries = discover_all(session_factory, {"shopee": ShopeeMock()}, pricing=PRICING, limit=2)
    assert [(s.category, s.items_seen) for s in summaries] == [("placas-de-video", 2)]


def test_migration_0004_adds_category_id(db_session):
    cols = {c["name"] for c in inspect(db_session.connection()).get_columns("collection_run")}
    assert "category_id" in cols


def test_migration_0004_downgrade_and_upgrade(alembic_runner, db_engine):
    def columns():
        return {c["name"] for c in inspect(db_engine).get_columns("collection_run")}

    alembic_runner.downgrade("0003")
    assert "category_id" not in columns()
    alembic_runner.upgrade("0004")
    assert "category_id" in columns()
    alembic_runner.upgrade("head")


class _Orig(Exception):
    def __init__(self, sqlstate):
        super().__init__(sqlstate)
        self.sqlstate = sqlstate


def _flaky_normalize(monkeypatch, failures: int, sqlstate: str = "40P01"):
    from sqlalchemy.exc import OperationalError

    from app.discovery import service

    real = service.normalize_listing
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] <= failures:
            raise OperationalError("INSERT ...", {}, _Orig(sqlstate))
        return real(*args, **kwargs)

    monkeypatch.setattr(service, "normalize_listing", flaky)
    monkeypatch.setattr(service.time, "sleep", lambda _s: None)
    return calls


def test_transient_db_error_is_retried(db_session, session_factory, shopee, gpu_row, monkeypatch):
    calls = _flaky_normalize(monkeypatch, failures=2)
    summary = _run(session_factory, Stub(items=[mk_raw()]))
    assert (summary.status, summary.items_new, summary.error_count) == ("succeeded", 1, 0)
    assert calls["n"] == 3 and _count(db_session, IntegrationError) == 0


def test_transient_error_exhausted_is_recorded(
    db_session, session_factory, shopee, gpu_row, monkeypatch
):
    _flaky_normalize(monkeypatch, failures=3)
    summary = _run(session_factory, Stub(items=[mk_raw(external_id="x"), mk_raw(external_id="y")]))
    assert (summary.status, summary.items_new, summary.error_count) == ("partial", 1, 1)
    err = db_session.scalars(select(IntegrationError)).one()
    assert err.error_type == "OperationalError" and err.context["attempts"] == 3


def test_non_transient_db_error_not_retried(
    db_session, session_factory, shopee, gpu_row, monkeypatch
):
    calls = _flaky_normalize(monkeypatch, failures=1, sqlstate="23514")
    summary = _run(session_factory, Stub(items=[mk_raw()]))
    assert summary.status == "failed" and calls["n"] == 1
