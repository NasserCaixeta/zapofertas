"""Guardas de consistência de origem (mock × real) em deal e price_snapshot.

Revision ID: 0003
Revises: 0002
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# price_snapshot.data_origin deve ser igual ao do listing.
SNAPSHOT_GUARD_FN = """
CREATE FUNCTION price_snapshot_origin_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_listing_origin data_origin;
BEGIN
    SELECT l.data_origin INTO v_listing_origin FROM listing l WHERE l.id = NEW.listing_id;
    IF NEW.data_origin IS DISTINCT FROM v_listing_origin THEN
        RAISE EXCEPTION 'snapshot data_origin must match listing'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;
"""

# deal.listing_id = snapshot.listing_id e deal.data_origin = snapshot = listing.
DEAL_GUARD_FN = """
CREATE FUNCTION deal_origin_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_snapshot_listing integer;
    v_snapshot_origin data_origin;
    v_listing_origin data_origin;
BEGIN
    SELECT s.listing_id, s.data_origin INTO v_snapshot_listing, v_snapshot_origin
      FROM price_snapshot s WHERE s.id = NEW.snapshot_id;
    SELECT l.data_origin INTO v_listing_origin FROM listing l WHERE l.id = NEW.listing_id;
    IF NEW.listing_id IS DISTINCT FROM v_snapshot_listing THEN
        RAISE EXCEPTION 'deal listing must match snapshot listing'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.data_origin IS DISTINCT FROM v_snapshot_origin
       OR NEW.data_origin IS DISTINCT FROM v_listing_origin THEN
        RAISE EXCEPTION 'deal data_origin must match snapshot and listing'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;
"""


def upgrade() -> None:
    op.execute(SNAPSHOT_GUARD_FN)
    op.execute(
        "CREATE TRIGGER price_snapshot_origin_guard BEFORE INSERT OR UPDATE ON price_snapshot "
        "FOR EACH ROW EXECUTE FUNCTION price_snapshot_origin_guard()"
    )
    op.execute(DEAL_GUARD_FN)
    op.execute(
        "CREATE TRIGGER deal_origin_guard BEFORE INSERT OR UPDATE ON deal "
        "FOR EACH ROW EXECUTE FUNCTION deal_origin_guard()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS deal_origin_guard ON deal")
    op.execute("DROP FUNCTION IF EXISTS deal_origin_guard()")
    op.execute("DROP TRIGGER IF EXISTS price_snapshot_origin_guard ON price_snapshot")
    op.execute("DROP FUNCTION IF EXISTS price_snapshot_origin_guard()")
