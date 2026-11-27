import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_defaults_are_safe(monkeypatch, base_env):
    s = Settings()
    assert s.dry_run is True and s.shopee_enabled is False and s.kill_switch is False
    assert s.mock_connectors is True and s.app_env == "test"


def test_enabled_shopee_without_secret_fails(base_env, monkeypatch):
    monkeypatch.setenv("SHOPEE_ENABLED", "true")
    monkeypatch.setenv("SHOPEE_APP_ID", "x")
    with pytest.raises(ValidationError, match="SHOPEE_APP_SECRET"):
        Settings()


def test_enabled_shopee_with_credentials_ok(base_env, monkeypatch):
    monkeypatch.setenv("SHOPEE_ENABLED", "true")
    monkeypatch.setenv("SHOPEE_APP_ID", "x")
    monkeypatch.setenv("SHOPEE_APP_SECRET", "y")
    s = Settings()
    assert s.shopee_enabled is True
    assert s.shopee_app_secret.get_secret_value() == "y"


def test_enabled_aliexpress_requires_tracking_id(base_env, monkeypatch):
    monkeypatch.setenv("ALIEXPRESS_ENABLED", "true")
    monkeypatch.setenv("ALIEXPRESS_APP_KEY", "k")
    monkeypatch.setenv("ALIEXPRESS_APP_SECRET", "s")
    with pytest.raises(ValidationError, match="ALIEXPRESS_TRACKING_ID"):
        Settings()


def test_amazon_and_ml_cannot_be_enabled_in_mvp(base_env, monkeypatch):
    monkeypatch.setenv("AMAZON_ENABLED", "true")
    with pytest.raises(ValidationError, match="AMAZON_ENABLED"):
        Settings()


def test_mercadolivre_cannot_be_enabled_in_mvp(base_env, monkeypatch):
    monkeypatch.setenv("MERCADOLIVRE_ENABLED", "true")
    with pytest.raises(ValidationError, match="MERCADOLIVRE_ENABLED"):
        Settings()


def test_invalid_app_env_rejected(base_env, monkeypatch):
    monkeypatch.setenv("APP_ENV", "dev")
    with pytest.raises(ValidationError):
        Settings()


def test_log_level_is_validated(base_env, monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "verbose")
    with pytest.raises(ValidationError, match="log_level"):
        Settings()


def test_log_level_is_case_insensitive(base_env, monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "debug")
    assert Settings().log_level == "DEBUG"
