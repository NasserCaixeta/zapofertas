"""Schema de curadoria, afiliados e publicação + guarda mock×real.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-27 16:17:09.920103

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Enum já criado na 0001 (só referenciado aqui).
DATA_ORIGIN = postgresql.ENUM("real", "mock", name="data_origin", create_type=False)
# Enums novos desta revisão.
CHANNEL_TYPE = postgresql.ENUM(
    "whatsapp_group", "telegram_channel", "dry_run", name="channel_type", create_type=False
)
DEAL_STATUS = postgresql.ENUM(
    "candidate",
    "rejected",
    "review",
    "approved",
    "published",
    "expired",
    name="deal_status",
    create_type=False,
)
LINK_ORIGIN = postgresql.ENUM("api", "manual", "mock", name="link_origin", create_type=False)
PUBLICATION_STATUS = postgresql.ENUM(
    "pending",
    "sending",
    "sent",
    "failed_retryable",
    "failed",
    "unknown",
    name="publication_status",
    create_type=False,
)
NEW_ENUMS = (CHANNEL_TYPE, DEAL_STATUS, LINK_ORIGIN, PUBLICATION_STATUS)

# Guarda no banco (defesa em profundidade além da checagem no publisher):
# - deal mock nunca vai para canal real (type <> 'dry_run');
# - canal real precisa estar autorizado.
# Em INSERT sempre; em UPDATE quando muda deal/canal ou quando a publicação passa
# a 'sending'/'sent' — assim registrar falha num canal desautorizado continua possível.
PUBLICATION_GUARD_FN = """
CREATE FUNCTION publication_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_deal_origin data_origin;
    v_channel_type channel_type;
    v_channel_authorized boolean;
BEGIN
    IF TG_OP = 'UPDATE'
       AND NEW.deal_id = OLD.deal_id
       AND NEW.channel_id = OLD.channel_id
       AND NOT (NEW.status IN ('sending', 'sent') AND NEW.status IS DISTINCT FROM OLD.status)
    THEN
        RETURN NEW;
    END IF;

    SELECT d.data_origin INTO v_deal_origin FROM deal d WHERE d.id = NEW.deal_id;
    SELECT c.type, c.authorized INTO v_channel_type, v_channel_authorized
      FROM channel c WHERE c.id = NEW.channel_id;

    IF v_channel_type <> 'dry_run' AND v_deal_origin = 'mock' THEN
        RAISE EXCEPTION 'mock deal cannot be published to real channel'
            USING ERRCODE = 'check_violation';
    END IF;
    IF v_channel_type <> 'dry_run' AND NOT v_channel_authorized THEN
        RAISE EXCEPTION 'channel not authorized' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;
"""

PUBLICATION_GUARD_TRIGGER = """
CREATE TRIGGER publication_guard
BEFORE INSERT OR UPDATE ON publication
FOR EACH ROW EXECUTE FUNCTION publication_guard();
"""


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    for enum in NEW_ENUMS:
        enum.create(bind, checkfirst=True)

    op.create_table(
        "channel",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("type", CHANNEL_TYPE, nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("external_id", sa.String(length=200), nullable=False),
        sa.Column("authorized", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("paused", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("daily_limit", sa.Integer(), nullable=False),
        sa.Column("min_interval_s", sa.Integer(), nullable=False),
        sa.Column("active_hours", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_channel")),
        sa.UniqueConstraint("type", "external_id", name=op.f("uq_channel_type_external_id")),
    )
    op.create_table(
        "retention_policy",
        sa.Column("marketplace_id", sa.Integer(), nullable=False),
        sa.Column("raw_payload_days", sa.Integer(), nullable=False),
        sa.Column("snapshot_days", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["marketplace_id"],
            ["marketplace.id"],
            name=op.f("fk_retention_policy_marketplace_id_marketplace"),
        ),
        sa.PrimaryKeyConstraint("marketplace_id", name=op.f("pk_retention_policy")),
    )
    op.create_table(
        "coupon",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("marketplace_id", sa.Integer(), nullable=False),
        sa.Column("listing_id", sa.Integer(), nullable=True),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("discount_value", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("discount_pct", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("min_order", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_public", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("data_origin", DATA_ORIGIN, nullable=False),
        sa.ForeignKeyConstraint(
            ["listing_id"],
            ["listing.id"],
            name=op.f("fk_coupon_listing_id_listing"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["marketplace_id"],
            ["marketplace.id"],
            name=op.f("fk_coupon_marketplace_id_marketplace"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_coupon")),
    )
    op.create_table(
        "watchlist_item",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("listing_id", sa.Integer(), nullable=False),
        sa.Column("interval_minutes", sa.Integer(), server_default=sa.text("120"), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "added_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["listing_id"],
            ["listing.id"],
            name=op.f("fk_watchlist_item_listing_id_listing"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_watchlist_item")),
        sa.UniqueConstraint("listing_id", name=op.f("uq_watchlist_item_listing_id")),
    )
    op.create_table(
        "deal",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("snapshot_id", sa.BigInteger(), nullable=False),
        sa.Column("listing_id", sa.Integer(), nullable=False),
        sa.Column("status", DEAL_STATUS, nullable=False),
        sa.Column(
            "rejection_reasons",
            sa.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column("score", sa.SmallInteger(), nullable=True),
        sa.Column("confidence", sa.Numeric(precision=3, scale=2), nullable=True),
        sa.Column("scoring_version", sa.String(length=32), nullable=True),
        sa.Column("data_origin", DATA_ORIGIN, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["listing_id"], ["listing.id"], name=op.f("fk_deal_listing_id_listing")
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"], ["price_snapshot.id"], name=op.f("fk_deal_snapshot_id_price_snapshot")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_deal")),
        sa.UniqueConstraint("snapshot_id", name=op.f("uq_deal_snapshot_id")),
    )
    op.create_table(
        "affiliate_link",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("deal_id", sa.Integer(), nullable=False),
        sa.Column("channel_id", sa.Integer(), nullable=True),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("short_url", sa.Text(), nullable=True),
        sa.Column("tracking_id", sa.String(length=128), nullable=True),
        sa.Column(
            "sub_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("generated_by", LINK_ORIGIN, nullable=False),
        sa.Column("validated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.ForeignKeyConstraint(
            ["channel_id"],
            ["channel.id"],
            name=op.f("fk_affiliate_link_channel_id_channel"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["deal_id"],
            ["deal.id"],
            name=op.f("fk_affiliate_link_deal_id_deal"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_affiliate_link")),
    )
    op.create_table(
        "deal_score",
        sa.Column("deal_id", sa.Integer(), nullable=False),
        sa.Column("components", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("weights", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("total", sa.SmallInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["deal_id"], ["deal.id"], name=op.f("fk_deal_score_deal_id_deal"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("deal_id", name=op.f("pk_deal_score")),
    )
    op.create_table(
        "publication",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("deal_id", sa.Integer(), nullable=False),
        sa.Column("channel_id", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("status", PUBLICATION_STATUS, nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("external_message_id", sa.String(length=200), nullable=True),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["channel_id"], ["channel.id"], name=op.f("fk_publication_channel_id_channel")
        ),
        sa.ForeignKeyConstraint(["deal_id"], ["deal.id"], name=op.f("fk_publication_deal_id_deal")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_publication")),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_publication_idempotency_key")),
    )
    op.execute(PUBLICATION_GUARD_FN)
    op.execute(PUBLICATION_GUARD_TRIGGER)


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DROP TRIGGER IF EXISTS publication_guard ON publication")
    op.execute("DROP FUNCTION IF EXISTS publication_guard()")
    op.drop_table("publication")
    op.drop_table("deal_score")
    op.drop_table("affiliate_link")
    op.drop_table("deal")
    op.drop_table("watchlist_item")
    op.drop_table("coupon")
    op.drop_table("retention_policy")
    op.drop_table("channel")
    bind = op.get_bind()
    for enum in reversed(NEW_ENUMS):
        enum.drop(bind, checkfirst=True)
