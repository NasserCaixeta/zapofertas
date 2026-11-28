"""Curadoria inline no pipeline mock (descoberta e watchlist) contra Postgres real."""

from collections import Counter
from datetime import timedelta
from itertools import count

import pytest
from sqlalchemy import func, select

from app.catalog.seed import DEFAULT_CATEGORIES_PATH, seed
from app.connectors.mock import AliExpressMock, AmazonMock, MercadoLivreMock, ShopeeMock
from app.core.models_base import utcnow
from app.curation import service as curation_service
from app.curation.config import load_scoring_config
from app.curation.models import Deal
from app.curation.service import CurationContext
from app.discovery.models import WatchlistItem
from app.discovery.service import discover_all
from app.discovery.watchlist import refresh_watchlist
from app.pricing.models import PriceSnapshot
from tests.db.test_discovery_service import PRICING

CURATION = CurationContext(config=load_scoring_config(), app_env="local")
REGISTRY = {
    "aliexpress": AliExpressMock(),
    "amazon": AmazonMock(),
    "mercadolivre": MercadoLivreMock(),
    "shopee": ShopeeMock(),
}


def _clock(start=None):
    ticks = count()
    base = start or utcnow()
    return lambda: base + timedelta(seconds=next(ticks))


def _count(db_session, model):
    return db_session.scalar(select(func.count()).select_from(model))


def test_pipeline_twice_produces_expected_distribution(db_session, session_factory):
    seed(db_session, DEFAULT_CATEGORIES_PATH)
    clock = _clock()
    for _ in range(2):
        summaries = discover_all(
            session_factory, REGISTRY, pricing=PRICING, limit=50, curation=CURATION, now=clock
        )
        assert all(s.curation_errors == 0 for s in summaries)

    deals = db_session.scalars(select(Deal)).all()
    assert len(deals) == _count(db_session, PriceSnapshot) == 128
    # os 30 review da 1ª rodada foram superados pelos snapshots da 2ª (rejected não é tocado)
    assert Counter(d.status for d in deals) == {"review": 30, "expired": 30, "rejected": 68}
    reasons = Counter(r for d in deals for r in d.rejection_reasons)
    assert reasons["unavailable"] == 24
    assert reasons["accessory"] == 24
    assert reasons["below_sane_price"] == 24
    assert reasons["shipping_unknown_international"] == 32
    assert reasons["low_confidence"] == 60
    assert reasons["superseded"] == 30
    assert all(d.scoring_version == CURATION.config.version for d in deals)
    assert all(d.score is not None and d.score_breakdown is not None for d in deals)
    total = Counter()
    for s in summaries:
        total.update(s.decisions)
    assert total == {"review": 30, "rejected": 34}


def test_curation_failure_keeps_snapshot(db_session, session_factory, monkeypatch):
    seed(db_session, DEFAULT_CATEGORIES_PATH)

    def boom(*_a, **_k):
        raise RuntimeError("bug na curadoria")

    monkeypatch.setattr(curation_service, "evaluate_snapshot", boom)
    summaries = discover_all(
        session_factory,
        {"shopee": ShopeeMock()},
        pricing=PRICING,
        limit=50,
        curation=CURATION,
        now=_clock(),
    )
    seen = sum(s.items_seen for s in summaries)
    assert seen == 16 and _count(db_session, PriceSnapshot) == 16
    assert _count(db_session, Deal) == 0
    assert all(s.status == "succeeded" for s in summaries)
    assert sum(s.curation_errors for s in summaries) == 16


def test_without_curation_no_deals(db_session, session_factory):
    seed(db_session, DEFAULT_CATEGORIES_PATH)
    discover_all(session_factory, {"shopee": ShopeeMock()}, pricing=PRICING, limit=50)
    assert _count(db_session, PriceSnapshot) == 16 and _count(db_session, Deal) == 0


def test_watchlist_evaluates_snapshots(db_session, session_factory):
    seed(db_session, DEFAULT_CATEGORIES_PATH)
    past = utcnow() - timedelta(hours=5)
    discover_all(
        session_factory, {"shopee": ShopeeMock()}, pricing=PRICING, limit=50, now=lambda: past
    )
    listing_id = db_session.scalar(select(PriceSnapshot.listing_id).limit(1))
    db_session.add(WatchlistItem(listing_id=listing_id, interval_minutes=60))
    db_session.flush()

    [summary] = refresh_watchlist(
        session_factory, {"shopee": ShopeeMock()}, pricing=PRICING, curation=CURATION
    )

    assert summary.items_seen == 1 and sum(summary.decisions.values()) == 1
    deal = db_session.scalar(select(Deal))
    assert deal is not None and deal.listing_id == listing_id


@pytest.mark.parametrize("env", ["local"])
def test_cli_prints_curation_line(db_session, session_factory, base_env, capsys, env):
    from app.core.config import Settings
    from app.discovery.run import main

    seed(db_session, DEFAULT_CATEGORIES_PATH)
    settings = Settings(app_env=env)
    code = main(
        ["--once", "--marketplace", "shopee"],
        session_factory=session_factory,
        registry={"shopee": ShopeeMock()},
        settings=settings,
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "CURADORIA aprovados=0 revisão=10 rejeitados=6 falhas=0" in out
    assert _count(db_session, Deal) == 16


def test_cli_invalid_scoring_config_exits_2(db_session, session_factory, base_env, tmp_path):
    from app.core.config import Settings
    from app.discovery.run import main

    bad = tmp_path / "scoring.yaml"
    bad.write_text("version: x\n", encoding="utf-8")
    settings = Settings(app_env="local", scoring_config_path=bad)
    with pytest.raises(SystemExit) as exc:
        main(["--once"], session_factory=session_factory, registry={}, settings=settings)
    assert exc.value.code == 2
