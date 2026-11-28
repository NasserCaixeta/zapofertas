"""Relatório de decisões da curadoria (insumo da calibração da fase 9).

Uso: `uv run python -m app.curation.report [--days N] [--marketplace CODE] [--top N]`.
Lê as views `deal_decision_daily` e `deal_reason_daily` (migration 0006), por dia UTC de
`deal.evaluated_at`. `review` lista os motivos que impediram a aprovação.
"""

import argparse
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.models_base import utcnow

STATUS_ORDER = ("approved", "review", "rejected", "candidate", "published", "expired")


@dataclass(frozen=True)
class CurationReport:
    since: date
    total: int
    by_status: dict[str, int]
    by_marketplace: dict[str, dict[str, int]]
    top_reasons: list[tuple[str, str, int]]
    versions: list[str]
    avg_score: dict[str, Decimal | None]


def build_report(
    session: Session, *, since: date, marketplace: str | None = None, top: int = 10
) -> CurationReport:
    params: dict[str, Any] = {"since": since, "marketplace": marketplace, "top": top}
    rows = session.execute(
        text(
            "SELECT marketplace, status, scoring_version, deals, avg_score "
            "FROM deal_decision_daily WHERE day >= :since "
            "AND (CAST(:marketplace AS text) IS NULL OR marketplace = :marketplace)"
        ),
        params,
    ).all()
    by_status: dict[str, int] = {}
    by_marketplace: dict[str, dict[str, int]] = {}
    score_sum: dict[str, Decimal] = {}
    score_n: dict[str, int] = {}
    versions: set[str] = set()
    for mkt, status, version, deals, avg in rows:
        by_status[status] = by_status.get(status, 0) + deals
        per = by_marketplace.setdefault(mkt, {})
        per[status] = per.get(status, 0) + deals
        if version:
            versions.add(version)
        if avg is not None:
            score_sum[status] = score_sum.get(status, Decimal(0)) + Decimal(avg) * deals
            score_n[status] = score_n.get(status, 0) + deals
    reasons = session.execute(
        text(
            "SELECT status, reason, sum(deals)::int AS n FROM deal_reason_daily "
            "WHERE day >= :since "
            "AND (CAST(:marketplace AS text) IS NULL OR marketplace = :marketplace) "
            "GROUP BY status, reason ORDER BY n DESC, status, reason LIMIT :top"
        ),
        params,
    ).all()
    return CurationReport(
        since=since,
        total=sum(by_status.values()),
        by_status=dict(sorted(by_status.items())),
        by_marketplace={k: dict(sorted(v.items())) for k, v in sorted(by_marketplace.items())},
        top_reasons=[(s, r, n) for s, r, n in reasons],
        versions=sorted(versions),
        avg_score={
            s: (score_sum[s] / score_n[s]).quantize(Decimal("0.1")) if score_n.get(s) else None
            for s in by_status
        },
    )


def _ordered(statuses: dict[str, int]) -> list[str]:
    return sorted(statuses, key=lambda s: STATUS_ORDER.index(s) if s in STATUS_ORDER else 99)


def render(report: CurationReport) -> str:
    if report.total == 0:
        return f"Curadoria desde {report.since}: nenhum deal avaliado."
    lines = [
        f"Curadoria desde {report.since} (dia UTC) · deals={report.total} · "
        f"versões: {', '.join(report.versions) or '-'}",
        "",
        "STATUS       deals      %   score médio",
    ]
    for status in _ordered(report.by_status):
        n = report.by_status[status]
        pct = Decimal(100 * n) / report.total
        avg = report.avg_score.get(status)
        lines.append(f"{status:<10} {n:>7} {pct:>6.1f}   {avg if avg is not None else '-'}")
    lines += ["", "POR MARKETPLACE"]
    for mkt, statuses in report.by_marketplace.items():
        parts = " ".join(f"{s}={statuses[s]}" for s in _ordered(statuses))
        lines.append(f"{mkt:<13} {parts}")
    lines += ["", "MOTIVOS (status · motivo · deals)"]
    for status, reason, n in report.top_reasons:
        lines.append(f"{status:<10} {reason:<32} {n:>6}")
    return "\n".join(lines)


def main(argv: list[str] | None = None, *, session_factory: Callable[[], Any] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.curation.report", description=__doc__)
    parser.add_argument("--days", type=int, default=7, help="janela em dias (default 7)")
    parser.add_argument("--marketplace", help="só este marketplace (código)")
    parser.add_argument("--top", type=int, default=10, help="nº de motivos (default 10)")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if args.days < 1 or args.top < 1:
        parser.error("--days e --top devem ser >= 1")
    if session_factory is None:
        from app.core.db import get_sessionmaker

        session_factory = get_sessionmaker()
    since = (utcnow() - timedelta(days=args.days - 1)).date()
    with session_factory() as session:
        report = build_report(session, since=since, marketplace=args.marketplace, top=args.top)
    print(render(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
