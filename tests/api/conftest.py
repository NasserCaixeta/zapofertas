import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings


@pytest.fixture
def client(base_env):
    get_settings.cache_clear()
    from app.api.main import app

    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


@pytest.fixture
def healthy(monkeypatch):
    monkeypatch.setattr("app.api.main.check_db", lambda: True)
    monkeypatch.setattr("app.api.main.check_redis", lambda: True)
