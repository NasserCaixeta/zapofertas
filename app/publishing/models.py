"""Canais de publicação e outbox de publicações."""

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import ForeignKey, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.models_base import Base, channel_type_enum, publication_status_enum

if TYPE_CHECKING:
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
    e canal não autorizado (ver migration 0002)."""

    __tablename__ = "publication"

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

    deal: Mapped["Deal"] = relationship()
    channel: Mapped[Channel] = relationship()
