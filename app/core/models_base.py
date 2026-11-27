"""Base declarativa, tipos compartilhados e enums Postgres do schema."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import DateTime, Enum, MetaData, Numeric
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

DataOrigin = Literal["real", "mock"]

# Enums Postgres (nomes estáveis; criados/dropados explicitamente nas migrations).
data_origin_enum = Enum("real", "mock", name="data_origin")
identifier_type_enum = Enum(
    "ean",
    "gtin",
    "mpn",
    "asin",
    "mlb_catalog",
    "shopee_item",
    "ae_product",
    "sku",
    name="identifier_type",
)
snapshot_source_enum = Enum("api", "manual", "mock", name="snapshot_source")
run_status_enum = Enum("running", "succeeded", "failed", "partial", name="run_status")
deal_status_enum = Enum(
    "candidate", "rejected", "review", "approved", "published", "expired", name="deal_status"
)
channel_type_enum = Enum("whatsapp_group", "telegram_channel", "dry_run", name="channel_type")
publication_status_enum = Enum(
    "pending", "sending", "sent", "failed_retryable", "failed", "unknown", name="publication_status"
)
link_origin_enum = Enum("api", "manual", "mock", name="link_origin")

# Dinheiro: sempre NUMERIC(12,2) ↔ Decimal. Nunca float.
Money = Numeric(12, 2, asdecimal=True)


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {  # noqa: RUF012 — API do SQLAlchemy
        datetime: DateTime(timezone=True),
        Decimal: Money,
        dict[str, Any]: JSONB,
    }
