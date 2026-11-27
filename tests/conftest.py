import pytest

from app.core.config import Settings

# Variáveis lidas por Settings que podem vazar do ambiente do desenvolvedor.
_SETTINGS_ENV_VARS = [name.upper() for name in Settings.model_fields]


@pytest.fixture
def base_env(monkeypatch):
    """Ambiente mínimo e isolado: ignora `.env` local e variáveis do shell."""
    for name in _SETTINGS_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+psycopg://zap:zap@localhost:5432/zapofertas_test"
    )
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    return monkeypatch
