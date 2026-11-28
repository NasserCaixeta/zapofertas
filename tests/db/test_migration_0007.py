"""Migration 0007: outbox enriquecido e cupom/condições no snapshot."""

from sqlalchemy import inspect, text

PUB_COLS = {
    "listing_id",
    "product_id",
    "affiliate_link_id",
    "final_price",
    "price_bucket",
    "coupon_code",
    "message",
    "dry_run",
    "created_at",
    "last_attempt_at",
}


def _cols(engine, table):
    return {c["name"] for c in inspect(engine).get_columns(table)}


def test_0007_objects_exist(db_engine):
    assert _cols(db_engine, "publication") >= PUB_COLS
    assert {"coupon_code", "conditions"} <= _cols(db_engine, "price_snapshot")


def test_0007_downgrade_backfill_and_upgrade(alembic_runner, db_engine):
    alembic_runner.downgrade("0006")
    assert not _cols(db_engine, "publication") & PUB_COLS
    assert "coupon_code" not in _cols(db_engine, "price_snapshot")
    # Publicação criada no schema antigo ganha listing_id/final_price no upgrade.
    with db_engine.begin() as conn:
        conn.execute(text("INSERT INTO marketplace (code, name) VALUES ('m7', 'M7')"))
        conn.execute(
            text(
                "INSERT INTO listing (marketplace_id, external_id, canonical_url, title,"
                " data_origin)"
                " SELECT id, 'x7', 'https://e/x7', 'X', 'mock' FROM marketplace WHERE code='m7'"
            )
        )
        conn.execute(
            text(
                "INSERT INTO price_snapshot (listing_id, observed_at, price, final_price,"
                " available, source, data_origin) SELECT id, now(), 10, 12, true, 'mock', 'mock'"
                " FROM listing WHERE external_id='x7'"
            )
        )
        conn.execute(
            text(
                "INSERT INTO deal (snapshot_id, listing_id, status, data_origin)"
                " SELECT s.id, s.listing_id, 'approved', 'mock' FROM price_snapshot s"
                " JOIN listing l ON l.id = s.listing_id WHERE l.external_id='x7'"
            )
        )
        conn.execute(
            text(
                "INSERT INTO channel (type, name, external_id, daily_limit, min_interval_s,"
                " active_hours) VALUES ('dry_run', 'd', 'd7', 1, 0, '{}')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO publication (deal_id, channel_id, idempotency_key, status,"
                " scheduled_at) SELECT d.id, c.id, 'k7', 'pending', now() FROM deal d, channel c"
                " WHERE c.external_id='d7'"
            )
        )
    try:
        alembic_runner.upgrade("head")
        assert _cols(db_engine, "publication") >= PUB_COLS
        with db_engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT p.listing_id = d.listing_id, p.final_price FROM publication p"
                    " JOIN deal d ON d.id = p.deal_id WHERE p.idempotency_key = 'k7'"
                )
            ).one()
        assert row[0] is True and str(row[1]) == "12.00"
    finally:
        with db_engine.begin() as conn:
            conn.execute(text("DELETE FROM publication WHERE idempotency_key = 'k7'"))
            conn.execute(text("DELETE FROM channel WHERE external_id = 'd7'"))
            conn.execute(
                text(
                    "DELETE FROM deal WHERE listing_id IN"
                    " (SELECT id FROM listing WHERE external_id = 'x7')"
                )
            )
            conn.execute(
                text(
                    "DELETE FROM price_snapshot WHERE listing_id IN"
                    " (SELECT id FROM listing WHERE external_id = 'x7')"
                )
            )
            conn.execute(text("DELETE FROM listing WHERE external_id = 'x7'"))
            conn.execute(text("DELETE FROM marketplace WHERE code = 'm7'"))
