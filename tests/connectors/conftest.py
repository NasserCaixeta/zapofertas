import pytest

from app.catalog.seed import CategorySpec
from app.core.config import Settings

DB = "postgresql+psycopg://zap:zap@localhost:5432/zapofertas_test"
REDIS = "redis://localhost:6379/0"


def _settings(base_env, **overrides) -> Settings:
    return Settings(database_url=DB, redis_url=REDIS, **{"app_env": "local", **overrides})


@pytest.fixture
def settings_local(base_env) -> Settings:
    return _settings(base_env)


@pytest.fixture
def settings_prod_mock_flag_on(base_env) -> Settings:
    return _settings(base_env, app_env="production", mock_connectors=True)


@pytest.fixture
def settings_local_shopee_enabled(base_env) -> Settings:
    return _settings(base_env, shopee_enabled=True, shopee_app_id="id", shopee_app_secret="s")


@pytest.fixture
def settings_prod_shopee_enabled(base_env) -> Settings:
    return _settings(
        base_env,
        app_env="production",
        shopee_enabled=True,
        shopee_app_id="id",
        shopee_app_secret="s",
    )


class _StubConnector:
    def __init__(self, marketplace: str) -> None:
        self.marketplace = marketplace
        self.capabilities = frozenset()
        self.data_origin = "mock"

    def discover(self, category, limit):
        return []

    def get_item(self, external_id):
        return None

    def make_affiliate_link(self, canonical_url, sub_ids):
        raise NotImplementedError


@pytest.fixture
def fake_factories():
    return {
        code: (lambda code=code: _StubConnector(code))
        for code in ("shopee", "aliexpress", "amazon", "mercadolivre")
    }


@pytest.fixture
def gpu_category() -> CategorySpec:
    return CategorySpec(
        slug="placas-de-video",
        name="Placas de vídeo",
        config={"keywords": ["rtx"], "min_sane_price": "400.00", "accessory_blocklist": []},
    )
