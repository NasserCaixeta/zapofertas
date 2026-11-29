"""Relatório de calibração shadow sobre coletas e decisões de origem real."""

import argparse
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import Date, Text, case, cast, distinct, func, select
from sqlalchemy.orm import Session

from app.catalog.models import Listing, Marketplace
from app.core.config import MARKETPLACE_CODES
from app.core.models_base import utcnow
from app.curation.models import Deal, DealScore
from app.discovery.models import CollectionRun


@dataclass(frozen=True)
class DecisionCounts:
    marketplace: str
    scoring_version: str | None
    days: int
    total: int
    approved: int
    review: int
    rejected: int

    @property
    def unknown(self) -> int:
        return self.total - self.approved - self.review - self.rejected

    @property
    def approval_rate(self) -> Decimal | None:
        classified = self.total - self.unknown
        if classified:
            return (Decimal(100 * self.approved) / classified).quantize(Decimal("0.1"))
        return None


@dataclass(frozen=True)
class ReasonCount:
    marketplace: str
    scoring_version: str | None
    reason: str
    count: int


@dataclass(frozen=True)
class CollectionCounts:
    marketplace: str
    days: int
    succeeded: int
    partial: int
    failed: int
    running: int
    items_seen: int
    errors: int


@dataclass(frozen=True)
class Report:
    since: date
    until: date
    collections: list[CollectionCounts]
    decisions: list[DecisionCounts]
    reasons: list[ReasonCount]


def build_report(
    session: Session, *, since: date, until: date, marketplace: str | None = None, top: int = 10
) -> Report:
    if since >= until or top < 1:
        raise ValueError("use since < until e top >= 1")
    start = datetime.combine(since, time.min, tzinfo=UTC)
    end = datetime.combine(until, time.min, tzinfo=UTC)
    # O estado de publicação muda. A decisão ficou no breakdown a partir da fase 9.
    legacy = case(
        (Deal.status == "published", "approved"),
        (Deal.status.in_(("approved", "review", "rejected")), cast(Deal.status, Text)),
    )
    decisions = (
        select(
            Marketplace.code.label("marketplace"),
            Deal.scoring_version,
            cast(func.timezone("UTC", Deal.evaluated_at), Date).label("day"),
            func.coalesce(DealScore.components["decision"].astext, legacy).label("decision"),
            func.coalesce(
                DealScore.components["decision_reasons"],
                func.to_jsonb(Deal.rejection_reasons),
            ).label("reasons"),
        )
        .select_from(Deal)
        .join(Listing, Listing.id == Deal.listing_id)
        .join(Marketplace, Marketplace.id == Listing.marketplace_id)
        .outerjoin(DealScore, DealScore.deal_id == Deal.id)
        .where(Deal.data_origin == "real", Deal.evaluated_at >= start, Deal.evaluated_at < end)
    )
    collection_day = cast(func.timezone("UTC", CollectionRun.started_at), Date)
    collections = (
        select(
            Marketplace.code,
            func.count(distinct(collection_day)),
            func.count().filter(CollectionRun.status == "succeeded"),
            func.count().filter(CollectionRun.status == "partial"),
            func.count().filter(CollectionRun.status == "failed"),
            func.count().filter(CollectionRun.status == "running"),
            func.sum(CollectionRun.items_seen),
            func.sum(CollectionRun.error_count),
        )
        .select_from(CollectionRun)
        .join(Marketplace, Marketplace.id == CollectionRun.marketplace_id)
        .where(
            CollectionRun.data_origin == "real",
            CollectionRun.started_at >= start,
            CollectionRun.started_at < end,
        )
        .group_by(Marketplace.code)
        .order_by(Marketplace.code)
    )
    if marketplace is not None:
        decisions = decisions.where(Marketplace.code == marketplace)
        collections = collections.where(Marketplace.code == marketplace)
    d = decisions.subquery()
    group = (d.c.marketplace, d.c.scoring_version)
    decision_rows = (
        select(
            *group,
            func.count(distinct(d.c.day)),
            func.count(),
            func.count().filter(d.c.decision == "approved"),
            func.count().filter(d.c.decision == "review"),
            func.count().filter(d.c.decision == "rejected"),
        )
        .group_by(*group)
        .order_by(*group)
    )
    reason = func.jsonb_array_elements_text(d.c.reasons).column_valued(joins_implicitly=True)
    count = func.count()
    reasons = (
        select(*group, reason, count)
        .where(d.c.decision.in_(("review", "rejected")))
        .group_by(*group, reason)
        .order_by(count.desc(), *group, reason)
        .limit(top)
    )
    return Report(
        since,
        until,
        [CollectionCounts(*row) for row in session.execute(collections)],
        [DecisionCounts(*row) for row in session.execute(decision_rows)],
        [ReasonCount(*row) for row in session.execute(reasons)],
    )


def render(report: Report) -> str:
    lines = [
        f"Shadow · {report.since} até {report.until} (UTC, fim exclusivo)",
        "",
        "COLETAS REAIS",
    ]
    if not report.collections:
        lines.append("Sem coletas reais na janela.")
    for collection in report.collections:
        lines.append(
            f"{collection.marketplace} dias={collection.days} "
            f"sucesso={collection.succeeded} parciais={collection.partial} "
            f"falhas={collection.failed} em_andamento={collection.running} "
            f"itens={collection.items_seen} erros={collection.errors}"
        )
    lines += ["", "DECISÕES REAIS POR VERSÃO"]
    if not report.decisions:
        lines.append("Sem avaliações reais na janela.")
    for decision in report.decisions:
        rate = f"{decision.approval_rate}%" if decision.approval_rate is not None else "-"
        lines.append(
            f"{decision.marketplace} versão={decision.scoring_version or '-'} dias={decision.days} "
            f"total={decision.total} aprovadas={decision.approved} revisão={decision.review} "
            f"rejeitadas={decision.rejected} decisão_desconhecida={decision.unknown} "
            f"taxa_aprovação={rate}"
        )
    lines += ["", "MOTIVOS MAIS FREQUENTES"]
    for reason in report.reasons:
        lines.append(
            f"{reason.marketplace} versão={reason.scoring_version or '-'} "
            f"motivo={reason.reason} total={reason.count}"
        )
    return "\n".join(lines)


def main(
    argv: list[str] | None = None, *, session_factory: Callable[[], Session] | None = None
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=7, help="dias completos por janela")
    parser.add_argument(
        "--until", type=date.fromisoformat, help="limite exclusivo UTC (AAAA-MM-DD)"
    )
    parser.add_argument("--compare", action="store_true", help="mostra também a janela anterior")
    parser.add_argument("--marketplace", choices=MARKETPLACE_CODES)
    parser.add_argument("--top", type=int, default=10, help="quantidade de motivos por relatório")
    args = parser.parse_args(argv)
    if args.days < 1 or args.top < 1:
        parser.error("--days e --top devem ser >= 1")
    if session_factory is None:
        from app.core.db import get_sessionmaker

        session_factory = get_sessionmaker()
    end = args.until or utcnow().date()
    try:
        span = timedelta(days=args.days)
        start = end - span
        periods = [(start - span, start), (start, end)] if args.compare else [(start, end)]
    except OverflowError:
        parser.error("--days excede o intervalo disponível")
    with session_factory() as session:
        for since, until in periods:
            print(
                render(
                    build_report(
                        session,
                        since=since,
                        until=until,
                        marketplace=args.marketplace,
                        top=args.top,
                    )
                )
            )
            print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
