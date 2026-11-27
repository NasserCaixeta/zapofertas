"""Configuração da aplicação, validada na subida (pydantic-settings)."""

from functools import lru_cache
from typing import Literal, Self

from pydantic import PostgresDsn, RedisDsn, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MarketplaceCode = Literal["shopee", "aliexpress", "amazon", "mercadolivre"]
MARKETPLACE_CODES: tuple[MarketplaceCode, ...] = ("shopee", "aliexpress", "amazon", "mercadolivre")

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

    shopee_enabled: bool = False
    shopee_app_id: str | None = None
    shopee_app_secret: SecretStr | None = None

    aliexpress_enabled: bool = False
    aliexpress_app_key: str | None = None
    aliexpress_app_secret: SecretStr | None = None
    aliexpress_tracking_id: str | None = None

    amazon_enabled: bool = False
    mercadolivre_enabled: bool = False

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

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
