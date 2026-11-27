"""Engine e sessões SQLAlchemy (síncrono, psycopg 3).

`engine` e `SessionLocal` são criados sob demanda (no primeiro acesso), para que
importar este módulo não exija configuração válida.
"""

from collections.abc import Iterator
from functools import lru_cache
from typing import Any

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

CHECK_TIMEOUT_S = 2


@lru_cache
def get_engine() -> Engine:
    return create_engine(
        str(get_settings().database_url),
        pool_pre_ping=True,
        connect_args={"connect_timeout": CHECK_TIMEOUT_S},
    )


@lru_cache
def get_sessionmaker() -> sessionmaker[Session]:
    import app.models  # noqa: F401 — registra todos os mappers antes do primeiro uso

    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def get_session() -> Iterator[Session]:
    """Dependência FastAPI / helper: uma sessão por unidade de trabalho."""
    session = get_sessionmaker()()
    try:
        yield session
    finally:
        session.close()


def check_db() -> bool:
    """`SELECT 1` com timeout de 2 s. Nunca levanta."""
    try:
        with get_engine().connect() as conn:
            conn.execute(text(f"SET LOCAL statement_timeout = {CHECK_TIMEOUT_S * 1000}"))
            conn.execute(text("SELECT 1"))
        return True
    except Exception:  # health check reporta, não propaga
        return False


def __getattr__(name: str) -> Any:
    if name == "engine":
        return get_engine()
    if name == "SessionLocal":
        return get_sessionmaker()
    raise AttributeError(name)
