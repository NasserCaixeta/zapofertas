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


def test_settings_pricing_and_schedule_defaults(base_env):
    from decimal import Decimal

    from app.pricing.final_price import PricingConfig

    s = Settings()
    assert s.usd_brl == Decimal("5.50") and s.tax_reference_uf == "SP"
    assert s.tax_icms_rate == Decimal("0.18")
    assert s.tax_ii_threshold_usd == Decimal("50")
    assert s.tax_ii_rate_below == Decimal("0") and s.tax_ii_rate_above == Decimal("0.60")
    assert s.tax_ii_deduction_usd == Decimal("20")
    assert (s.discovery_interval_minutes, s.watchlist_interval_minutes) == (30, 120)
    assert s.retention_hour_utc == 4 and s.discovery_limit_per_category == 50
    cfg = PricingConfig.from_settings(s)
    assert cfg.icms_rate == Decimal("0.18") and cfg.usd_brl == Decimal("5.50")


def test_settings_pricing_overridable_by_env(base_env, monkeypatch):
    from decimal import Decimal

    monkeypatch.setenv("TAX_ICMS_RATE", "0.20")
    monkeypatch.setenv("USD_BRL", "6.10")
    s = Settings()
    assert s.tax_icms_rate == Decimal("0.20") and s.usd_brl == Decimal("6.10")


@pytest.mark.parametrize(
    ("var", "value"),
    [("TAX_ICMS_RATE", "1"), ("TAX_II_RATE_ABOVE", "-0.1"), ("USD_BRL", "0")],
)
def test_settings_rejects_invalid_rates(base_env, monkeypatch, var, value):
    monkeypatch.setenv(var, value)
    with pytest.raises(ValidationError):
        Settings()


def test_settings_rejects_float_rate(base_env):
    with pytest.raises(ValidationError, match="float"):
        Settings(tax_icms_rate=0.18)
