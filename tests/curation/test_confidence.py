"""Confiança 0..1, separada do score (design §8)."""

from datetime import timedelta
from decimal import Decimal

import pytest

from app.curation.confidence import compute_confidence
from tests.curation.factories import CFG, NOW, make_facts, make_stats, rich_stats

D = Decimal
PEERS = {"product_id": 7, "peer_prices": (D("1000.00"),)}


def conf(app_env="local", now=NOW, **overrides):
    return compute_confidence(make_facts(**overrides), CFG, now=now, app_env=app_env)


def test_no_history_confidence_below_auto():
    best = conf(history=make_stats(), **PEERS)
    assert best.total == D("0.40")
    assert best.total < CFG.thresholds.auto_min_confidence
    assert best.components["history_days"] == 0 and best.components["snapshots"] == 0


def test_one_previous_snapshot_still_low():
    c = conf(history=make_stats(snapshot_count=1, history_days=0), **PEERS)
    assert c.total == D("0.42")


def test_full_history_confidence():
    c = conf(history=rich_stats(), **PEERS)
    assert c.total == D("1.00")
    assert c.source_factor == D("1.0")
    assert set(c.components) == {
        "history_days",
        "snapshots",
        "freshness",
        "completeness",
        "product_match",
    }


def test_domestic_unknown_shipping_reduces_confidence():
    full = conf(history=rich_stats(), **PEERS)
    unknown = conf(history=rich_stats(), shipping_cost=None, **PEERS)
    assert full.total - unknown.total == D("0.10")
    assert unknown.components["completeness"] == D("0.5000")


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        pytest.param({"product_id": None, "peer_prices": ()}, "0.85", id="no-product"),
        pytest.param({"product_id": 7, "peer_prices": ()}, "0.92", id="product-alone"),
        pytest.param(PEERS, "1.00", id="with-peers"),
    ],
)
def test_product_match(overrides, expected):
    assert conf(history=rich_stats(), **overrides).total == D(expected)


@pytest.mark.parametrize(
    ("app_env", "source", "origin", "expected"),
    [
        pytest.param("local", "mock", "mock", "1.00", id="mock-local"),
        pytest.param("test", "mock", "mock", "1.00", id="mock-test"),
        pytest.param("staging", "mock", "mock", "0.50", id="mock-staging"),
        pytest.param("production", "manual", "real", "0.85", id="manual"),
        pytest.param("production", "api", "real", "1.00", id="api"),
    ],
)
def test_source_factor_by_env(app_env, source, origin, expected):
    c = conf(app_env=app_env, source=source, data_origin=origin, history=rich_stats(), **PEERS)
    assert c.total == D(expected)


def test_freshness_decays_with_age():
    c = conf(now=NOW + timedelta(minutes=30), history=rich_stats(), **PEERS)
    assert c.components["freshness"] == D("0.5000")
    assert c.total == D("0.97")


def test_confidence_floors_not_rounds():
    # 13/14 × 0.40 + 0.20 + 0.05 + 0.20 + 0 = 0.821428… → 0.82 (nunca 0.83)
    c = conf(history=rich_stats(history_days=13, snapshot_count=10))
    assert c.total == D("0.82")


def test_hours_of_history_cannot_reach_auto_confidence():
    # muitos snapshots, frescor 1, tudo conhecido, com pares — mas 0 dias de histórico
    c = conf(history=rich_stats(history_days=0, snapshot_count=50), **PEERS)
    assert c.total == D("0.60")
    assert c.total < CFG.thresholds.auto_min_confidence
