"""Configuração da publicação (`config/publishing.yaml`), validada com Pydantic.

Erros levantam `PublishingConfigError`; o worker e os CLIs carregam o arquivo na subida.
"""

import string
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from app.core.config import DEFAULT_PUBLISHING_PATH, MarketplaceCode

__all__ = [
    "CHANNEL_TYPES",
    "DEFAULT_PUBLISHING_PATH",
    "TEMPLATE_FIELDS",
    "AffiliateConfig",
    "PublishingConfig",
    "PublishingConfigError",
    "Rules",
    "TemplateConfig",
    "load_publishing_config",
    "template_fields",
]

CHANNEL_TYPES: tuple[str, ...] = ("whatsapp_group", "telegram_channel", "dry_run")
TEMPLATE_FIELDS: frozenset[str] = frozenset(
    {
        "title",
        "final_price",
        "price_note",
        "reference_price",
        "reference_label",
        "discount_pct",
        "coupon_code",
        "conditions",
        "store",
        "seller",
        "affiliate_link",
        "list_price",
    }
)


class PublishingConfigError(ValueError):
    """Config de publicação inválida."""


def _reject_floats(value: Any) -> Any:
    if isinstance(value, float):
        raise ValueError('float não é aceito; escreva o decimal entre aspas (ex.: "0.05")')
    if isinstance(value, dict):
        for item in value.values():
            _reject_floats(item)
    if isinstance(value, list):
        for item in value:
            _reject_floats(item)
    return value


def template_fields(line: str) -> list[str]:
    """Campos referenciados numa linha; recusa acesso a atributo/índice, conversão e formato."""
    fields: list[str] = []
    for _literal, name, spec, conversion in string.Formatter().parse(line):
        if name is None:
            continue
        if name not in TEMPLATE_FIELDS:
            raise ValueError(f"campo de template desconhecido: {{{name}}}")
        if spec or conversion:
            raise ValueError(f"formatação/conversão não permitida em {{{name}}}")
        fields.append(name)
    return fields


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    @model_validator(mode="before")
    @classmethod
    def _no_float(cls, data: Any) -> Any:
        return _reject_floats(data)


class Rules(_Model):
    min_republish_hours: int = Field(default=24, ge=0)
    republish_price_drop_pct: Decimal = Field(default=Decimal("0.05"), gt=0, lt=1)
    product_window_hours: int = Field(default=12, ge=0)
    jitter_max_s: int = Field(default=90, ge=0)
    global_daily_limit: int = Field(default=100, ge=1)
    snapshot_max_age_minutes: int = Field(default=60, ge=1)
    reaper_sending_timeout_minutes: int = Field(default=10, ge=1)
    max_attempts: int = Field(default=3, ge=1)
    retry_backoff_base_s: int = Field(default=60, ge=1)
    retry_backoff_max_s: int = Field(default=1800, ge=1)
    dispatch_batch_size: int = Field(default=20, ge=1)
    enqueue_batch_size: int = Field(default=200, ge=1)


class AffiliateConfig(_Model):
    campaign: str = Field(min_length=1, max_length=64)
    mock_host: str = "mock.zapofertas.invalid"
    allowed_hosts: dict[MarketplaceCode, list[str]]

    @field_validator("allowed_hosts")
    @classmethod
    def _lower(cls, value: dict[str, list[str]]) -> dict[str, list[str]]:
        return {
            code: [h.strip().lower().rstrip(".") for h in hosts if h.strip()]
            for code, hosts in value.items()
        }


class TemplateConfig(_Model):
    format: Literal["whatsapp", "telegram_html", "plain"]
    lines: list[str] = Field(min_length=1)

    @field_validator("lines")
    @classmethod
    def _fields(cls, lines: list[str]) -> list[str]:
        fields_by_line = [set(template_fields(line)) for line in lines]
        if {"affiliate_link"} not in fields_by_line:
            raise ValueError("template precisa de uma linha com {affiliate_link} como único campo")
        return lines


class PublishingConfig(_Model):
    version: str = Field(min_length=1, max_length=32)
    timezone: str = "America/Sao_Paulo"
    rules: Rules = Rules()
    affiliate: AffiliateConfig
    templates: dict[str, TemplateConfig]
    channel_templates: dict[Literal["whatsapp_group", "telegram_channel", "dry_run"], str]

    @field_validator("timezone")
    @classmethod
    def _tz(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"timezone inválido: {value}") from exc
        return value

    @model_validator(mode="after")
    def _templates_exist(self) -> Self:
        missing = [t for t in CHANNEL_TYPES if t not in self.channel_templates]
        if missing:
            raise ValueError(f"channel_templates sem os tipos: {', '.join(missing)}")
        for channel_type, name in self.channel_templates.items():
            if name not in self.templates:
                raise ValueError(f"channel_templates.{channel_type}: template {name!r} inexistente")
        return self

    def template_for(self, channel_type: str) -> TemplateConfig:
        return self.templates[self.channel_templates[channel_type]]  # type: ignore[index]


def load_publishing_config(path: Path | str | None = None) -> PublishingConfig:
    path = Path(path) if path is not None else DEFAULT_PUBLISHING_PATH
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise PublishingConfigError(f"config de publicação não encontrado: {path}") from exc
    except yaml.YAMLError as exc:
        raise PublishingConfigError(f"YAML inválido em {path}: {exc}") from exc
    try:
        return PublishingConfig.model_validate(data or {})
    except ValidationError as exc:
        raise PublishingConfigError(f"config de publicação inválido ({path}): {exc}") from exc
