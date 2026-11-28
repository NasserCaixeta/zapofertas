"""Curadoria: deal.evaluated_at e views de métricas de decisão.

Revision ID: 0006
Revises: 0005
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Dia UTC da avaliação × marketplace × origem × status (× versão do scoring).
DEAL_DECISION_DAILY = """
CREATE VIEW deal_decision_daily AS
SELECT (d.evaluated_at AT TIME ZONE 'UTC')::date AS day,
       m.code AS marketplace,
       d.data_origin::text AS data_origin,
       d.status::text AS status,
       d.scoring_version,
       count(*) AS deals,
       round(avg(d.score), 1) AS avg_score,
       round(avg(d.confidence), 2) AS avg_confidence
  FROM deal d
  JOIN listing l ON l.id = d.listing_id
  JOIN marketplace m ON m.id = l.marketplace_id
 WHERE d.evaluated_at IS NOT NULL
 GROUP BY 1, 2, 3, 4, 5
"""

# Um motivo por linha (deal.rejection_reasons = por que não foi aprovado).
DEAL_REASON_DAILY = """
CREATE VIEW deal_reason_daily AS
SELECT (d.evaluated_at AT TIME ZONE 'UTC')::date AS day,
       m.code AS marketplace,
       d.data_origin::text AS data_origin,
       d.status::text AS status,
       r.reason,
       count(*) AS deals
  FROM deal d
  JOIN listing l ON l.id = d.listing_id
  JOIN marketplace m ON m.id = l.marketplace_id
 CROSS JOIN LATERAL unnest(d.rejection_reasons) AS r(reason)
 WHERE d.evaluated_at IS NOT NULL
 GROUP BY 1, 2, 3, 4, 5
"""


def upgrade() -> None:
    op.add_column("deal", sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(op.f("ix_deal_evaluated_at"), "deal", ["evaluated_at"])
    op.execute(DEAL_DECISION_DAILY)
    op.execute(DEAL_REASON_DAILY)


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS deal_reason_daily")
    op.execute("DROP VIEW IF EXISTS deal_decision_daily")
    op.drop_index(op.f("ix_deal_evaluated_at"), table_name="deal")
    op.drop_column("deal", "evaluated_at")
