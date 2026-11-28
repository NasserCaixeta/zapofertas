"""CHECKs de sanidade em coupon e índice em collection_run.category_id.

Revision ID: 0005
Revises: 0004
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECKS = {
    "ck_coupon_discount_pct_range": "discount_pct BETWEEN 0 AND 100",
    "ck_coupon_discount_value_non_negative": "discount_value >= 0",
    "ck_coupon_min_order_non_negative": "min_order >= 0",
}


def upgrade() -> None:
    for name, condition in CHECKS.items():
        op.create_check_constraint(op.f(name), "coupon", condition)
    op.create_index(op.f("ix_collection_run_category_id"), "collection_run", ["category_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_collection_run_category_id"), table_name="collection_run")
    for name in reversed(CHECKS):
        op.drop_constraint(op.f(name), "coupon", type_="check")
