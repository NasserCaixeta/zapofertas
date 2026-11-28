"""Outbox de publicação enriquecido (dedup, mensagem, tentativas) e cupom/condições no snapshot.

Revision ID: 0007
Revises: 0006
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Cupom efetivamente aplicado ao snapshot (chave de idempotência e mensagem) e
    # condições do desconto (só app, Pix...), que viram flags na mensagem (design §8).
    op.add_column("price_snapshot", sa.Column("coupon_code", sa.String(length=64), nullable=True))
    op.add_column(
        "price_snapshot",
        sa.Column(
            "conditions",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
    )

    op.add_column("publication", sa.Column("listing_id", sa.Integer(), nullable=True))
    op.add_column("publication", sa.Column("product_id", sa.Integer(), nullable=True))
    op.add_column("publication", sa.Column("affiliate_link_id", sa.Integer(), nullable=True))
    op.add_column(
        "publication", sa.Column("final_price", sa.Numeric(precision=12, scale=2), nullable=True)
    )
    op.add_column("publication", sa.Column("price_bucket", sa.String(length=32), nullable=True))
    op.add_column("publication", sa.Column("coupon_code", sa.String(length=64), nullable=True))
    op.add_column("publication", sa.Column("message", sa.Text(), nullable=True))
    op.add_column("publication", sa.Column("dry_run", sa.Boolean(), nullable=True))
    op.add_column(
        "publication",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.add_column(
        "publication", sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True)
    )
    # Backfill de linhas pré-existentes (o trigger publication_guard deixa passar: não muda
    # deal/canal nem o status).
    op.execute(
        """
        UPDATE publication p
           SET listing_id = d.listing_id,
               product_id = l.product_id,
               final_price = s.final_price
          FROM deal d
          JOIN listing l ON l.id = d.listing_id
          JOIN price_snapshot s ON s.id = d.snapshot_id
         WHERE d.id = p.deal_id
        """
    )
    op.alter_column("publication", "listing_id", nullable=False)
    op.create_foreign_key(
        op.f("fk_publication_listing_id_listing"), "publication", "listing", ["listing_id"], ["id"]
    )
    op.create_foreign_key(
        op.f("fk_publication_product_id_product"),
        "publication",
        "product",
        ["product_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        op.f("fk_publication_affiliate_link_id_affiliate_link"),
        "publication",
        "affiliate_link",
        ["affiliate_link_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_check_constraint(
        op.f("ck_publication_attempts_non_negative"), "publication", "attempts >= 0"
    )
    op.create_index(
        "ix_publication_channel_listing_created",
        "publication",
        ["channel_id", "listing_id", "created_at"],
    )
    op.create_index(
        "ix_publication_channel_product_created",
        "publication",
        ["channel_id", "product_id", "created_at"],
    )
    op.create_index("ix_publication_status_scheduled", "publication", ["status", "scheduled_at"])
    op.create_index(
        "ix_publication_channel_last_attempt", "publication", ["channel_id", "last_attempt_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_publication_channel_last_attempt", table_name="publication")
    op.drop_index("ix_publication_status_scheduled", table_name="publication")
    op.drop_index("ix_publication_channel_product_created", table_name="publication")
    op.drop_index("ix_publication_channel_listing_created", table_name="publication")
    op.drop_constraint(op.f("ck_publication_attempts_non_negative"), "publication", type_="check")
    op.drop_constraint(
        op.f("fk_publication_affiliate_link_id_affiliate_link"), "publication", type_="foreignkey"
    )
    op.drop_constraint(op.f("fk_publication_product_id_product"), "publication", type_="foreignkey")
    op.drop_constraint(op.f("fk_publication_listing_id_listing"), "publication", type_="foreignkey")
    for column in (
        "last_attempt_at",
        "created_at",
        "dry_run",
        "message",
        "coupon_code",
        "price_bucket",
        "final_price",
        "affiliate_link_id",
        "product_id",
        "listing_id",
    ):
        op.drop_column("publication", column)
    op.drop_column("price_snapshot", "conditions")
    op.drop_column("price_snapshot", "coupon_code")
