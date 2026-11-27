"""Links de afiliado gerados por deal/canal."""

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import ForeignKey, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.models_base import Base, link_origin_enum

if TYPE_CHECKING:
    from app.curation.models import Deal
    from app.publishing.models import Channel


class AffiliateLink(Base):
    __tablename__ = "affiliate_link"

    id: Mapped[int] = mapped_column(primary_key=True)
    deal_id: Mapped[int] = mapped_column(ForeignKey("deal.id", ondelete="CASCADE"))
    channel_id: Mapped[int | None] = mapped_column(ForeignKey("channel.id", ondelete="SET NULL"))
    url: Mapped[str] = mapped_column(Text)
    short_url: Mapped[str | None] = mapped_column(Text)
    tracking_id: Mapped[str | None] = mapped_column(String(128))
    sub_ids: Mapped[Any] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    generated_by: Mapped[str] = mapped_column(link_origin_enum)
    validated_at: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(String(32))

    deal: Mapped["Deal"] = relationship()
    channel: Mapped["Channel | None"] = relationship()
