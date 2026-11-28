"""Fixtures de banco: Postgres real (TEST_DATABASE_URL), uma transação por teste."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, make_url, text
from sqlalchemy.orm import Session

from app.catalog.models import Listing, Marketplace
from app.core.models_base import utcnow

REPO_ROOT = Path(__file__).resolve().parents[2]
SKIP_MSG = "suba o postgres: docker compose up -d postgres"


def _test_database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip(SKIP_MSG)
    # Guarda contra apagar o banco de desenvolvimento por engano.
    if not (make_url(url).database or "").endswith("_test"):
        raise RuntimeError(
            "TEST_DATABASE_URL deve apontar para um banco cujo nome termina em _test"
        )
    return url


def _alembic_config(url: str) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    # ConfigParser interpola `%`: escapar para URLs com senha percent-encoded.
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    cfg.attributes["configure_logger"] = False
    return cfg


class AlembicRunner:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg

    def upgrade(self, revision: str = "head") -> None:
        command.upgrade(self.cfg, revision)

    def downgrade(self, revision: str = "base") -> None:
        command.downgrade(self.cfg, revision)


@pytest.fixture(scope="session")
def db_engine() -> Iterator[Engine]:
    url = _test_database_url()
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover - depende do ambiente
        pytest.skip(f"{SKIP_MSG} ({exc.__class__.__name__})")
    # Esquema limpo a cada sessão de testes, depois migrations até head.
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    AlembicRunner(_alembic_config(url)).upgrade("head")
    yield engine
    engine.dispose()


@pytest.fixture
def alembic_runner(db_engine) -> Iterator[AlembicRunner]:
    runner = AlembicRunner(_alembic_config(db_engine.url.render_as_string(hide_password=False)))
    yield runner
    runner.upgrade("head")


@pytest.fixture
def db_session(db_engine) -> Iterator[Session]:
    conn = db_engine.connect()
    trans = conn.begin()
    session = Session(bind=conn, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        trans.rollback()
        conn.close()


def mk_marketplace(code: str) -> Marketplace:
    return Marketplace(code=code, name=code.title(), enabled=False)


def mk_listing(marketplace: Marketplace, external_id: str, data_origin: str = "mock") -> Listing:
    now = utcnow()
    return Listing(
        marketplace=marketplace,
        external_id=external_id,
        canonical_url=f"https://mock.zapofertas.invalid/{marketplace.code}/{external_id}",
        title=f"Item {external_id}",
        data_origin=data_origin,
        first_seen_at=now,
        last_seen_at=now,
    )


@pytest.fixture
def shopee(db_session) -> Marketplace:
    m = mk_marketplace("shopee")
    db_session.add(m)
    db_session.flush()
    return m


@pytest.fixture
def aliexpress(db_session) -> Marketplace:
    m = mk_marketplace("aliexpress")
    db_session.add(m)
    db_session.flush()
    return m


@pytest.fixture
def listing(db_session, shopee) -> Listing:
    item = mk_listing(shopee, "listing-1")
    db_session.add(item)
    db_session.flush()
    return item


@pytest.fixture
def session_factory(db_session):
    """Fábrica de sessões na mesma conexão/transação do teste (commit = savepoint)."""
    conn = db_session.connection()
    return lambda: Session(bind=conn, join_transaction_mode="create_savepoint")
