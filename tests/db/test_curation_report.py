"""Relatório de decisões da curadoria (views da migration 0006)."""

from datetime import timedelta

from app.curation.config import load_scoring_config
from app.curation.report import build_report, main
from app.curation.service import evaluate_snapshot
from tests.db.curation_helpers import NOW, mk_category, mk_history, mk_listing, mk_snapshot

CFG = load_scoring_config()


def _populate(db_session, shopee, aliexpress):
    gpu = mk_category(db_session)
    ok = mk_listing(db_session, shopee, gpu, "OK")
    mk_history(db_session, ok)
    snaps = [mk_snapshot(db_session, ok, "700.00")]
    for i in range(2):
        acc = mk_listing(db_session, shopee, gpu, f"ACC{i}", title="Suporte de placa")
        snaps.append(mk_snapshot(db_session, acc, "50.00"))
    intl = mk_listing(db_session, aliexpress, gpu, "INTL")
    snaps.append(mk_snapshot(db_session, intl, "1000.00", shipping=None, taxes="219.51"))
    new = mk_listing(db_session, aliexpress, gpu, "NEW")
    snaps.append(mk_snapshot(db_session, new, "1000.00"))
    for snap in snaps:
        evaluate_snapshot(db_session, snap.id, config=CFG, now=NOW, app_env="local")


def test_report_counts_from_views(db_session, shopee, aliexpress):
    _populate(db_session, shopee, aliexpress)

    report = build_report(db_session, since=(NOW - timedelta(days=1)).date())

    assert report.total == 5
    assert report.by_status == {"approved": 1, "rejected": 3, "review": 1}
    assert report.by_marketplace == {
        "aliexpress": {"rejected": 1, "review": 1},
        "shopee": {"approved": 1, "rejected": 2},
    }
    assert report.top_reasons[:2] == [
        ("rejected", "accessory", 2),
        ("rejected", "below_sane_price", 2),
    ]
    assert ("rejected", "shipping_unknown_international", 1) in report.top_reasons
    assert ("review", "low_confidence", 1) in report.top_reasons
    assert report.versions == [CFG.version]

    only_ali = build_report(
        db_session, since=(NOW - timedelta(days=1)).date(), marketplace="aliexpress"
    )
    assert only_ali.total == 2


def test_report_cli_prints_sections(db_session, session_factory, shopee, aliexpress, capsys):
    _populate(db_session, shopee, aliexpress)

    assert main(["--days", "2"], session_factory=session_factory) == 0

    out = capsys.readouterr().out
    for section in ("STATUS", "POR MARKETPLACE", "MOTIVOS", "approved", "accessory"):
        assert section in out


def test_report_empty_database(db_session, session_factory, capsys):
    assert main([], session_factory=session_factory) == 0
    assert "nenhum deal" in capsys.readouterr().out
