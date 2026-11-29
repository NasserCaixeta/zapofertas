"""Configuração da aplicação, validada na subida (pydantic-settings)."""

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import (
    AnyHttpUrl,
    Field,
    PostgresDsn,
    RedisDsn,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

MarketplaceCode = Literal["shopee", "aliexpress", "amazon", "mercadolivre"]
MARKETPLACE_CODES: tuple[MarketplaceCode, ...] = ("shopee", "aliexpress", "amazon", "mercadolivre")

DEFAULT_SCORING_PATH = Path(__file__).resolve().parents[2] / "config" / "scoring.yaml"
DEFAULT_PUBLISHING_PATH = Path(__file__).resolve().parents[2] / "config" / "publishing.yaml"

AppEnv = Literal["local", "test", "staging", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

# Campos obrigatórios quando o conector real do marketplace está habilitado.
_REQUIRED_WHEN_ENABLED: dict[str, tuple[str, ...]] = {
    "shopee": ("shopee_app_id", "shopee_app_secret"),
    "aliexpress": ("aliexpress_app_key", "aliexpress_app_secret", "aliexpress_tracking_id"),
}
# Marketplaces sem conector real no MVP (design §2).
_UNSUPPORTED_IN_MVP: tuple[str, ...] = ("amazon", "mercadolivre")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: AppEnv
    dry_run: bool = True
    database_url: PostgresDsn
    redis_url: RedisDsn
    log_level: LogLevel = "INFO"
    mock_connectors: bool = True
    kill_switch: bool = False
    shadow_mode: bool = False
    live_test_only: bool = True
    publishing_image_hosts: list[str] = Field(default_factory=list)

    telegram_bot_token: SecretStr | None = None
    telegram_channel_ids: list[str] = Field(default_factory=list)
    telegram_alert_chat_id: str | None = None
    waha_url: AnyHttpUrl | None = None
    waha_api_key: SecretStr | None = None
    waha_session: str = Field(default="default", pattern=r"^[A-Za-z0-9_-]+$")
    waha_group_ids: list[str] = Field(default_factory=list)

    shopee_enabled: bool = False
    shopee_app_id: str | None = None
    shopee_app_secret: SecretStr | None = None

    aliexpress_enabled: bool = False
    aliexpress_app_key: str | None = None
    aliexpress_app_secret: SecretStr | None = None
    aliexpress_tracking_id: str | None = None

    amazon_enabled: bool = False
    mercadolivre_enabled: bool = False

    # Preço final internacional (design §8). Hipóteses documentadas em docs/SETUP.md.
    usd_brl: Decimal = Field(default=Decimal("5.50"), gt=0)
    tax_reference_uf: str = Field(default="SP", min_length=2, max_length=2)
    tax_icms_rate: Decimal = Field(default=Decimal("0.18"), ge=0, lt=1)
    tax_ii_threshold_usd: Decimal = Field(default=Decimal("50"), ge=0)
    tax_ii_rate_below: Decimal = Field(default=Decimal("0"), ge=0, lt=1)
    tax_ii_rate_above: Decimal = Field(default=Decimal("0.60"), ge=0, lt=1)
    tax_ii_deduction_usd: Decimal = Field(default=Decimal("20"), ge=0)

    # Agenda (Celery Beat) e limites da descoberta (design §13).
    discovery_interval_minutes: int = Field(default=30, ge=1)
    watchlist_interval_minutes: int = Field(default=120, ge=1)
    retention_hour_utc: int = Field(default=4, ge=0, le=23)
    discovery_limit_per_category: int = Field(default=50, ge=1)
    discovery_lock_ttl_s: int = Field(default=900, ge=120)
    watchlist_lock_ttl_s: int = Field(default=3600, ge=120)

    # Curadoria (design §8): pesos, limiares e listas versionados em YAML.
    scoring_config_path: Path = DEFAULT_SCORING_PATH

    # Publicação (fase 5): regras anti-spam, allowlist de links e templates em YAML.
    publishing_config_path: Path = DEFAULT_PUBLISHING_PATH
    publishing_enqueue_interval_s: int = Field(default=300, ge=30)
    publishing_dispatch_interval_s: int = Field(default=30, ge=5)
    publishing_reap_interval_s: int = Field(default=300, ge=30)

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator(
        "usd_brl",
        "tax_icms_rate",
        "tax_ii_threshold_usd",
        "tax_ii_rate_below",
        "tax_ii_rate_above",
        "tax_ii_deduction_usd",
        mode="before",
    )
    @classmethod
    def _no_float(cls, value: object) -> object:
        if isinstance(value, float):
            raise ValueError("float não é aceito para valores decimais; use string")
        return value

    @field_validator("tax_reference_uf", mode="before")
    @classmethod
    def _upper_uf(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _check_publishers(self) -> Self:
        if (self.telegram_channel_ids or self.telegram_alert_chat_id) and not _has_value(
            self.telegram_bot_token
        ):
            raise ValueError("destinos Telegram exigem TELEGRAM_BOT_TOKEN")
        if self.waha_group_ids and (not self.waha_url or not _has_value(self.waha_api_key)):
            raise ValueError("destinos WhatsApp exigem WAHA_URL e WAHA_API_KEY")
        if self.waha_url and (
            self.waha_url.username
            or self.waha_url.password
            or self.waha_url.query
            or self.waha_url.fragment
            or self.waha_url.path not in (None, "", "/")
        ):
            raise ValueError("WAHA_URL precisa conter apenas a origem do gateway")
        return self

    @model_validator(mode="after")
    def _check_marketplaces(self) -> Self:
        errors: list[str] = []
        for code, fields in _REQUIRED_WHEN_ENABLED.items():
            if not getattr(self, f"{code}_enabled"):
                continue
            missing = [f.upper() for f in fields if not _has_value(getattr(self, f))]
            if missing:
                errors.append(
                    f"{code.upper()}_ENABLED=true exige as variáveis: {', '.join(missing)}"
                )
        for code in _UNSUPPORTED_IN_MVP:
            if getattr(self, f"{code}_enabled"):
                errors.append(f"{code.upper()}_ENABLED=true: conector real não suportado no MVP")
        if errors:
            raise ValueError("; ".join(errors))
        return self


def _has_value(value: object) -> bool:
    if value is None:
        return False
    if isinstance(value, SecretStr):
        return bool(value.get_secret_value().strip())
    return bool(str(value).strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
