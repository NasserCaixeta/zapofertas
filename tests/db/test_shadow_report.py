"""Relatório de calibração sobre uma amostra de coletas e avaliações reais."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from app.curation.config import load_scoring_config
from app.curation.models import Deal
from app.curation.service import evaluate_snapshot
from app.discovery.models import CollectionRun
from app.shadow.report import build_report, main
from tests.db.curation_helpers import NOW, mk_category, mk_history, mk_listing, mk_snapshot

CFG = load_scoring_config()


def test_shadow_keeps_original_decisions_and_excludes_mocks(db_session, shopee):
    category = mk_category(db_session)
    listing = mk_listing(db_session, shopee, category)
    mk_history(db_session, listing)
    approved = mk_snapshot(db_session, listing, "700.00")
    decision = evaluate_snapshot(db_session, approved.id, config=CFG, now=NOW, app_env="local")
    assert decision.status == "approved"
    rejected = mk_snapshot(
        db_session, listing, "700.00", available=False, at=NOW + timedelta(seconds=1)
    )
    evaluate_snapshot(db_session, rejected.id, config=CFG, now=NOW, app_env="local")
    assert db_session.get(Deal, decision.deal_id, populate_existing=True).status == "expired"

    mock = mk_listing(db_session, shopee, category, "MOCK", data_origin="mock")
    mock_snapshot = mk_snapshot(db_session, mock, "700.00")
    evaluate_snapshot(db_session, mock_snapshot.id, config=CFG, now=NOW, app_env="local")

    day = NOW.date()
    report = build_report(db_session, since=day, until=day + timedelta(days=1))
    assert len(report.decisions) == 1
    row = report.decisions[0]
    assert row.marketplace == "shopee"
    assert row.scoring_version == CFG.version
    assert row.total == 2
    assert row.approved == 1 and row.rejected == 1 and row.unknown == 0
    assert row.approval_rate == Decimal("50.0")
    assert [(r.reason, r.count) for r in report.reasons] == [("unavailable", 1)]


def test_shadow_compares_half_open_periods_and_counts_unknown_legacy(
    db_session, session_factory, shopee, aliexpress, capsys
):
    until = date(2026, 11, 29)
    cutoff = datetime.combine(until, datetime.min.time(), tzinfo=UTC)
    category = mk_category(db_session)
    for i, (marketplace, day, origin) in enumerate(
        [(shopee, 1, "real"), (shopee, 8, "real"), (shopee, 0, "real"), (aliexpress, 1, "mock")]
    ):
        at = cutoff - timedelta(days=day)
        listing = mk_listing(db_session, marketplace, category, str(i), data_origin=origin)
        snap = mk_snapshot(db_session, listing, "800.00", at=at)
        db_session.add_all(
            [
                Deal(
                    snapshot_id=snap.id,
                    listing_id=listing.id,
                    status="expired",
                    data_origin=origin,
                    evaluated_at=at,
                    rejection_reasons=["superseded"],
                ),
                CollectionRun(
                    marketplace_id=marketplace.id,
                    kind="discovery",
                    status="partial",
                    started_at=at,
                    items_seen=5,
                    error_count=2,
                    data_origin=origin,
                ),
            ]
        )
    db_session.flush()

    report = build_report(db_session, since=until - timedelta(days=7), until=until)
    assert len(report.decisions) == 1
    assert report.decisions[0].unknown == 1
    assert report.decisions[0].approval_rate is None
    assert report.reasons == []
    assert len(report.collections) == 1
    assert report.collections[0].days == report.collections[0].partial == 1
    assert report.collections[0].items_seen == 5 and report.collections[0].errors == 2

    assert (
        main(["--until", str(until), "--days", "7", "--compare"], session_factory=session_factory)
        == 0
    )
    output = capsys.readouterr().out
    assert "2026-11-15" in output and "2026-11-22" in output and "2026-11-29" in output
    assert output.count("shopee") == 4
    assert "aliexpress" not in output
