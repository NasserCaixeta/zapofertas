"""Histórico de preços (append-only)."""

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import ARRAY, CHAR, BigInteger, ForeignKey, Index, Numeric, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.models_base import Base, data_origin_enum, snapshot_source_enum

if TYPE_CHECKING:
    from app.catalog.models import Listing, Marketplace
    from app.discovery.models import CollectionRun


class PriceSnapshot(Base):
    __tablename__ = "price_snapshot"
    __table_args__ = (
        Index("ix_price_snapshot_listing_observed", "listing_id", text("observed_at DESC")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey("listing.id", ondelete="CASCADE"))
    observed_at: Mapped[datetime]
    list_price: Mapped[Decimal | None]
    price: Mapped[Decimal]
    price_with_coupon: Mapped[Decimal | None]
    shipping_cost: Mapped[Decimal | None]
    estimated_taxes: Mapped[Decimal | None]
    final_price: Mapped[Decimal | None]
    currency: Mapped[str] = mapped_column(CHAR(3), default="BRL", server_default="BRL")
    installments: Mapped[dict[str, Any] | None]
    available: Mapped[bool]
    rating: Mapped[Decimal | None] = mapped_column(Numeric(3, 2))
    rating_count: Mapped[int | None]
    sold_count: Mapped[int | None]
    source: Mapped[str] = mapped_column(snapshot_source_enum)
    data_origin: Mapped[str] = mapped_column(data_origin_enum)
    collection_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("collection_run.id", ondelete="SET NULL")
    )
    raw: Mapped[dict[str, Any] | None]
    # Cupom efetivamente aplicado (`price_with_coupon`) e condições do desconto (migration 0007).
    coupon_code: Mapped[str | None] = mapped_column(String(64))
    conditions: Mapped[list[str]] = mapped_column(
        ARRAY(Text), default=list, server_default=text("'{}'::text[]")
    )

    listing: Mapped["Listing"] = relationship()
    collection_run: Mapped["CollectionRun | None"] = relationship()


class RetentionPolicy(Base):
    """Dias de retenção por marketplace: payload bruto (`raw`) e snapshots."""

    __tablename__ = "retention_policy"

    marketplace_id: Mapped[int] = mapped_column(ForeignKey("marketplace.id"), primary_key=True)
    raw_payload_days: Mapped[int]
    snapshot_days: Mapped[int]

    marketplace: Mapped["Marketplace"] = relationship()
