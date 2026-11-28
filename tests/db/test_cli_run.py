"""CLI `python -m app.discovery.run --once` contra Postgres real com mocks."""

import pytest
from sqlalchemy import func, select

from app.catalog.models import Listing
from app.catalog.seed import DEFAULT_CATEGORIES_PATH, seed
from app.connectors.registry import build_registry
from app.core.config import Settings
from app.discovery.run import main
from app.pricing.models import PriceSnapshot


@pytest.fixture
def settings(base_env) -> Settings:
    return Settings(app_env="local")


def _count(db_session, model):
    return db_session.scalar(select(func.count()).select_from(model))


def test_cli_once_writes_listings_and_snapshots(db_session, session_factory, settings, capsys):
    seed(db_session, DEFAULT_CATEGORIES_PATH)
    registry = build_registry(settings)
    kwargs = {"session_factory": session_factory, "registry": registry, "settings": settings}

    assert main(["--once"], **kwargs) == 0
    listings, snapshots = _count(db_session, Listing), _count(db_session, PriceSnapshot)
    out = capsys.readouterr().out
    assert listings > 0 and snapshots == listings
    assert "shopee" in out and "placas-de-video" in out and "TOTAL" in out

    assert main(["--once"], **kwargs) == 0
    assert _count(db_session, Listing) == listings
    assert _count(db_session, PriceSnapshot) == 2 * listings


def test_cli_filters_marketplace_and_category(db_session, session_factory, settings, capsys):
    seed(db_session, DEFAULT_CATEGORIES_PATH)
    code = main(
        ["--once", "--marketplace", "amazon", "--category", "smartphones", "--limit", "2"],
        session_factory=session_factory,
        registry=build_registry(settings),
        settings=settings,
    )
    assert code == 0 and _count(db_session, Listing) == 2
    assert "shopee" not in capsys.readouterr().out


def test_cli_unknown_category_is_usage_error(db_session, session_factory, settings):
    seed(db_session, DEFAULT_CATEGORIES_PATH)
    with pytest.raises(SystemExit) as exc:
        main(
            ["--once", "--category", "nao-existe"],
            session_factory=session_factory,
            registry=build_registry(settings),
            settings=settings,
        )
    assert exc.value.code == 2


def test_cli_requires_once(settings):
    with pytest.raises(SystemExit) as exc:
        main([], settings=settings, registry={}, session_factory=lambda: None)
    assert exc.value.code == 2


class _PartialConnector:
    marketplace = "shopee"
    data_origin = "mock"

    def __init__(self):
        from app.connectors.base import Capability

        self.capabilities = frozenset({Capability.DISCOVER_DEALS})

    def discover(self, category, limit):
        from tests.db.test_normalize import mk_raw

        return [mk_raw(external_id="ok"), mk_raw(external_id="eur", currency="EUR")]


def test_cli_exit_1_when_any_run_partial(db_session, session_factory, settings, capsys):
    seed(db_session, DEFAULT_CATEGORIES_PATH)
    code = main(
        ["--once", "--category", "placas-de-video"],
        session_factory=session_factory,
        registry={"shopee": _PartialConnector()},
        settings=settings,
    )
    assert code == 1 and "partial" in capsys.readouterr().out
