"""Canais de publicação e outbox de publicações."""

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.models_base import Base, channel_type_enum, publication_status_enum

if TYPE_CHECKING:
    from app.affiliate.models import AffiliateLink
    from app.curation.models import Deal


class Channel(Base):
    __tablename__ = "channel"
    __table_args__ = (UniqueConstraint("type", "external_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(channel_type_enum)
    name: Mapped[str] = mapped_column(String(200))
    external_id: Mapped[str] = mapped_column(String(200))
    authorized: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    paused: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    daily_limit: Mapped[int]
    min_interval_s: Mapped[int]
    active_hours: Mapped[dict[str, Any]]


class Publication(Base):
    """Outbox. Um trigger no banco (`publication_guard`) impede deal mock em canal real
    e canal não autorizado (ver migration 0002).

    `listing_id`/`product_id`/`final_price`/`coupon_code` são cópias do momento do
    enfileiramento (regras de dedup e republicação, migration 0007); `message` é o texto
    efetivamente enviado e `dry_run` diz se foi para o DryRunPublisher.
    """

    __tablename__ = "publication"
    __table_args__ = (
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        Index("ix_publication_channel_listing_created", "channel_id", "listing_id", "created_at"),
        Index("ix_publication_channel_product_created", "channel_id", "product_id", "created_at"),
        Index("ix_publication_status_scheduled", "status", "scheduled_at"),
        Index("ix_publication_channel_last_attempt", "channel_id", "last_attempt_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    deal_id: Mapped[int] = mapped_column(ForeignKey("deal.id"))
    channel_id: Mapped[int] = mapped_column(ForeignKey("channel.id"))
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    status: Mapped[str] = mapped_column(publication_status_enum)
    attempts: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    external_message_id: Mapped[str | None] = mapped_column(String(200))
    scheduled_at: Mapped[datetime]
    sent_at: Mapped[datetime | None]
    last_error: Mapped[str | None] = mapped_column(Text)
    listing_id: Mapped[int] = mapped_column(ForeignKey("listing.id"))
    product_id: Mapped[int | None] = mapped_column(ForeignKey("product.id", ondelete="SET NULL"))
    affiliate_link_id: Mapped[int | None] = mapped_column(
        ForeignKey("affiliate_link.id", ondelete="SET NULL")
    )
    final_price: Mapped[Decimal | None]
    price_bucket: Mapped[str | None] = mapped_column(String(32))
    coupon_code: Mapped[str | None] = mapped_column(String(64))
    message: Mapped[str | None] = mapped_column(Text)
    dry_run: Mapped[bool | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_attempt_at: Mapped[datetime | None]

    deal: Mapped["Deal"] = relationship()
    channel: Mapped[Channel] = relationship()
    affiliate_link: Mapped["AffiliateLink | None"] = relationship()
