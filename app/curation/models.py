"""Curadoria: cupons, deals (candidatos a publicação) e breakdown do score."""

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    ARRAY,
    CheckConstraint,
    ForeignKey,
    Numeric,
    SmallInteger,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.models_base import Base, data_origin_enum, deal_status_enum

if TYPE_CHECKING:
    from app.catalog.models import Listing, Marketplace
    from app.pricing.models import PriceSnapshot


class Coupon(Base):
    __tablename__ = "coupon"
    __table_args__ = (
        CheckConstraint("discount_pct BETWEEN 0 AND 100", name="discount_pct_range"),
        CheckConstraint("discount_value >= 0", name="discount_value_non_negative"),
        CheckConstraint("min_order >= 0", name="min_order_non_negative"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    marketplace_id: Mapped[int] = mapped_column(ForeignKey("marketplace.id"))
    listing_id: Mapped[int | None] = mapped_column(ForeignKey("listing.id", ondelete="CASCADE"))
    code: Mapped[str] = mapped_column(String(64))
    discount_value: Mapped[Decimal | None]
    discount_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    min_order: Mapped[Decimal | None]
    valid_from: Mapped[datetime | None]
    valid_until: Mapped[datetime | None]
    is_public: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    data_origin: Mapped[str] = mapped_column(data_origin_enum)

    marketplace: Mapped["Marketplace"] = relationship()
    listing: Mapped["Listing | None"] = relationship()


class Deal(Base):
    __tablename__ = "deal"

    id: Mapped[int] = mapped_column(primary_key=True)
    snapshot_id: Mapped[int] = mapped_column(ForeignKey("price_snapshot.id"), unique=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey("listing.id"))
    status: Mapped[str] = mapped_column(deal_status_enum)
    rejection_reasons: Mapped[list[str]] = mapped_column(
        ARRAY(Text), default=list, server_default=text("'{}'::text[]")
    )
    score: Mapped[int | None] = mapped_column(SmallInteger)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(3, 2))
    scoring_version: Mapped[str | None] = mapped_column(String(32))
    data_origin: Mapped[str] = mapped_column(data_origin_enum)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # Instante da última avaliação da curadoria (métricas por dia; migration 0006).
    evaluated_at: Mapped[datetime | None] = mapped_column(index=True)

    snapshot: Mapped["PriceSnapshot"] = relationship()
    listing: Mapped["Listing"] = relationship()
    score_breakdown: Mapped["DealScore | None"] = relationship(
        back_populates="deal", uselist=False, cascade="all, delete-orphan"
    )


class DealScore(Base):
    __tablename__ = "deal_score"

    deal_id: Mapped[int] = mapped_column(
        ForeignKey("deal.id", ondelete="CASCADE"), primary_key=True
    )
    components: Mapped[dict[str, Any]]
    weights: Mapped[dict[str, Any]]
    total: Mapped[int] = mapped_column(SmallInteger)

    deal: Mapped[Deal] = relationship(back_populates="score_breakdown")
