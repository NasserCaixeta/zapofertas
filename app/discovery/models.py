"""Execuções de coleta e erros de integração."""

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import BigInteger, ForeignKey, String, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.models_base import Base, data_origin_enum, run_status_enum

if TYPE_CHECKING:
    from app.catalog.models import Listing, Marketplace


class CollectionRun(Base):
    __tablename__ = "collection_run"

    id: Mapped[int] = mapped_column(primary_key=True)
    marketplace_id: Mapped[int] = mapped_column(ForeignKey("marketplace.id"))
    kind: Mapped[str] = mapped_column(String(32))
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("category.id", ondelete="SET NULL"), index=True
    )
    status: Mapped[str] = mapped_column(run_status_enum)
    started_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]
    items_seen: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    items_new: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    error_count: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    data_origin: Mapped[str] = mapped_column(data_origin_enum)

    marketplace: Mapped["Marketplace"] = relationship()


class IntegrationError(Base):
    __tablename__ = "integration_error"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    marketplace_id: Mapped[int] = mapped_column(ForeignKey("marketplace.id"))
    collection_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("collection_run.id", ondelete="SET NULL")
    )
    occurred_at: Mapped[datetime] = mapped_column(server_default=func.now())
    operation: Mapped[str] = mapped_column(String(64))
    error_type: Mapped[str] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(Text)
    http_status: Mapped[int | None]
    retryable: Mapped[bool]
    context: Mapped[dict[str, Any]] = mapped_column(
        default=dict, server_default=text("'{}'::jsonb")
    )

    marketplace: Mapped["Marketplace"] = relationship()
    collection_run: Mapped[CollectionRun | None] = relationship()


class WatchlistItem(Base):
    """Anúncio acompanhado periodicamente (gera histórico para o Deal Score)."""

    __tablename__ = "watchlist_item"

    id: Mapped[int] = mapped_column(primary_key=True)
    listing_id: Mapped[int] = mapped_column(
        ForeignKey("listing.id", ondelete="CASCADE"), unique=True
    )
    interval_minutes: Mapped[int] = mapped_column(default=120, server_default=text("120"))
    active: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    added_at: Mapped[datetime] = mapped_column(server_default=func.now())

    listing: Mapped["Listing"] = relationship()
