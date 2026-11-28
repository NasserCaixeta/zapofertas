"""Descoberta síncrona local, sem Celery (prova o pipeline com os mocks).

Uso: `uv run python -m app.discovery.run --once [--marketplace CODE] [--category SLUG]
[--limit N]`. Cada snapshot novo é avaliado pela curadoria (config/scoring.yaml). Exit 0
se todos os runs terminaram `succeeded`/`skipped` sem falha de curadoria; 1 se algum
ficou `partial`/`failed` ou alguma avaliação falhou; 2 em erro de uso ou config de
scoring inválida. A execução periódica é responsabilidade
do Celery Beat; este comando não usa lock (não rode em paralelo com o worker apontando
para o mesmo banco).
"""

import argparse
import sys
from collections.abc import Callable, Mapping
from typing import Any

from sqlalchemy import func, select

from app.catalog.models import Listing, Product
from app.connectors.base import MarketplaceConnector
from app.core.config import Settings
from app.core.logging import configure_logging
from app.curation.config import ScoringConfigError, load_scoring_config
from app.curation.service import CurationContext
from app.discovery.service import RunSummary, active_categories, discover_all
from app.pricing.final_price import PricingConfig
from app.pricing.models import PriceSnapshot


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.discovery.run", description=__doc__)
    parser.add_argument("--once", action="store_true", help="executa um ciclo e sai")
    parser.add_argument("--marketplace", help="só este marketplace (código)")
    parser.add_argument("--category", help="só esta categoria (slug)")
    parser.add_argument("--limit", type=int, help="itens por (marketplace, categoria)")
    parser.add_argument("--log-level", default="WARNING", help="nível dos logs JSON")
    return parser


def _line(s: RunSummary) -> str:
    return (
        f"{s.marketplace:<13} {s.category or '-':<22} {s.status:<9} "
        f"vistos={s.items_seen:<4} novos={s.items_new:<4} erros={s.error_count:<3} "
        f"run={s.run_id if s.run_id is not None else '-'}"
    )


def main(
    argv: list[str] | None = None,
    *,
    session_factory: Callable[[], Any] | None = None,
    registry: Mapping[str, MarketplaceConnector] | None = None,
    settings: Settings | None = None,
) -> int:
    parser = _parser()
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if not args.once:
        parser.error("use --once (a execução periódica é feita pelo Celery Beat)")

    if settings is None:
        from app.core.config import get_settings

        settings = get_settings()
    if session_factory is None:
        from app.core.db import get_sessionmaker

        session_factory = get_sessionmaker()
    if registry is None:
        from app.connectors.registry import build_registry

        registry = build_registry(settings)
    if argv is None:
        configure_logging(args.log_level)
    try:
        scoring = load_scoring_config(settings.scoring_config_path)
    except ScoringConfigError as exc:
        parser.error(str(exc))
    curation = CurationContext(config=scoring, app_env=settings.app_env)

    with session_factory() as session:
        categories = active_categories(session)
    if args.category:
        categories = [c for c in categories if c.slug == args.category]
        if not categories:
            parser.error(f"categoria inexistente ou inativa: {args.category}")
    if args.marketplace:
        if args.marketplace not in registry:
            parser.error(f"marketplace fora do registry: {args.marketplace}")
        registry = {args.marketplace: registry[args.marketplace]}

    summaries = discover_all(
        session_factory,
        registry,
        pricing=PricingConfig.from_settings(settings),
        limit=args.limit or settings.discovery_limit_per_category,
        categories=categories,
        curation=curation,
    )

    for s in summaries:
        if s.items_seen or s.error_count or s.status not in ("succeeded", "skipped"):
            print(_line(s))
    with session_factory() as session:
        listings = session.scalar(select(func.count()).select_from(Listing))
        snapshots = session.scalar(select(func.count()).select_from(PriceSnapshot))
        products = session.scalar(select(func.count()).select_from(Product))
    empty = sum(1 for s in summaries if s.status == "succeeded" and not s.items_seen)
    skipped = sum(1 for s in summaries if s.status == "skipped")
    failed = sum(1 for s in summaries if s.status == "failed")
    partial = sum(1 for s in summaries if s.status == "partial")
    print(
        f"TOTAL runs={len(summaries)} (vazios={empty} pulados={skipped} parciais={partial} "
        f"falhos={failed}) "
        f"vistos={sum(s.items_seen for s in summaries)} "
        f"novos={sum(s.items_new for s in summaries)} "
        f"erros={sum(s.error_count for s in summaries)} | banco: listings={listings} "
        f"snapshots={snapshots} produtos={products}"
    )
    decisions: dict[str, int] = {}
    for s in summaries:
        for status, n in s.decisions.items():
            decisions[status] = decisions.get(status, 0) + n
    curation_errors = sum(s.curation_errors for s in summaries)
    print(
        f"CURADORIA aprovados={decisions.get('approved', 0)} "
        f"revisão={decisions.get('review', 0)} rejeitados={decisions.get('rejected', 0)} "
        f"falhas={curation_errors} (versão {scoring.version}; detalhes: "
        "python -m app.curation.report)"
    )
    return 1 if failed or partial or curation_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
