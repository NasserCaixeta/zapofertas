"""Lotes concorrentes em conexões distintas (commits reais): sem deadlock nem duplicata."""

import threading
from decimal import Decimal

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import sessionmaker

from app.catalog.identifiers import normalize_gtin
from app.catalog.models import Category, Listing, Marketplace, Product
from app.catalog.seed import CategorySpec
from app.connectors.base import Capability
from app.core.models_base import Base
from app.discovery.models import IntegrationError
from app.discovery.service import discover_category
from tests.db.test_discovery_service import PRICING
from tests.db.test_normalize import mk_raw

N = 40


def _gtin(i: int) -> str:
    body = f"789{i:09d}"
    for c in "0123456789":
        if normalize_gtin(body + c):
            return body + c
    raise AssertionError


@pytest.fixture
def committed(db_engine):
    import app.models  # noqa: F401

    factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with factory() as s:
        s.add_all([Marketplace(code=c, name=c) for c in ("amazon", "mercadolivre", "shopee")])
        s.add_all([Category(slug=c, name=c, config={}) for c in ("cat-a", "cat-b")])
        s.commit()
    yield factory
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    with db_engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))


class _Barrier:
    marketplace = "amazon"
    data_origin = "mock"
    capabilities = frozenset({Capability.DISCOVER_DEALS})

    def __init__(self, marketplace, items, barrier):
        self.marketplace, self.items, self.barrier = marketplace, items, barrier

    def discover(self, category, limit):
        self.barrier.wait(timeout=10)
        return self.items


def _run_parallel(factory, jobs):
    results, errors = [None] * len(jobs), []

    def worker(i, connector, slug):
        try:
            results[i] = discover_category(
                factory, connector, CategorySpec(slug=slug, name=slug), pricing=PRICING, limit=N
            )
        except Exception as exc:  # pragma: no cover - falha do teste
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i, *job)) for i, job in enumerate(jobs)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not errors
    return results


def _count(factory, model):
    with factory() as s:
        return s.scalar(select(func.count()).select_from(model))


def test_parallel_marketplaces_sharing_gtins_complete(committed):
    barrier = threading.Barrier(2)
    amazon = [
        mk_raw("amazon", f"A{i}", identifiers={"ean": _gtin(i)}, price=Decimal("100.00"))
        for i in range(N)
    ]
    ml = [
        mk_raw("mercadolivre", f"M{i}", identifiers={"gtin": _gtin(i)}, price=Decimal("100.00"))
        for i in reversed(range(N))
    ]
    results = _run_parallel(
        committed,
        [
            (_Barrier("amazon", amazon, barrier), "cat-a"),
            (_Barrier("mercadolivre", ml, barrier), "cat-a"),
        ],
    )
    assert [(r.status, r.items_new, r.error_count) for r in results] == [
        ("succeeded", N, 0),
        ("succeeded", N, 0),
    ]
    assert _count(committed, Product) == N and _count(committed, Listing) == 2 * N
    assert _count(committed, IntegrationError) == 0


def test_same_listings_in_two_categories_reverse_order_complete(committed):
    barrier = threading.Barrier(2)
    items = [mk_raw("shopee", f"S{i}", category_hint=None) for i in range(N)]
    results = _run_parallel(
        committed,
        [
            (_Barrier("shopee", items, barrier), "cat-a"),
            (_Barrier("shopee", list(reversed(items)), barrier), "cat-b"),
        ],
    )
    assert [(r.status, r.error_count) for r in results] == [("succeeded", 0), ("succeeded", 0)]
    assert sum(r.items_new for r in results) == N
    assert _count(committed, Listing) == N and _count(committed, IntegrationError) == 0
