"""Watchlist: re-consulta periódica (via `get_item`) de anúncios acompanhados.

Um item vence quando seu último snapshot é mais antigo que `interval_minutes` (ou não
existe). Um `CollectionRun` (`kind="watchlist"`) por marketplace com itens vencidos.
`get_item → None` conta como visto e é logado; o item não é desativado (pode ser
indisponibilidade transitória do marketplace).
"""

from collections import defaultdict
from collections.abc import Mapping
from datetime import datetime

import structlog
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.catalog.models import Listing, Marketplace
from app.connectors.base import Capability, MarketplaceConnector, RawListing
from app.core.models_base import utcnow
from app.curation.service import CurationContext
from app.discovery.errors import current_error_hook, is_recorded, make_error_hook
from app.discovery.models import WatchlistItem
from app.discovery.service import (
    Clock,
    RunCounters,
    RunStatus,
    RunSummary,
    SessionFactory,
    finish_run,
    persist_items,
    record_error_safely,
    start_run,
)
from app.pricing.final_price import PricingConfig
from app.pricing.models import PriceSnapshot

log = structlog.get_logger(__name__)


def due_watchlist(session: Session, *, now: datetime) -> list[tuple[WatchlistItem, str]]:
    last_seen = (
        select(PriceSnapshot.listing_id, func.max(PriceSnapshot.observed_at).label("last"))
        .group_by(PriceSnapshot.listing_id)
        .subquery()
    )
    interval = func.make_interval(0, 0, 0, 0, 0, WatchlistItem.interval_minutes)
    stmt = (
        select(WatchlistItem, Marketplace.code)
        .join(Listing, Listing.id == WatchlistItem.listing_id)
        .join(Marketplace, Marketplace.id == Listing.marketplace_id)
        .outerjoin(last_seen, last_seen.c.listing_id == Listing.id)
        .where(
            WatchlistItem.active.is_(True),
            (last_seen.c.last.is_(None)) | (last_seen.c.last + interval <= now),
        )
        .order_by(WatchlistItem.id)
    )
    return [(item, code) for item, code in session.execute(stmt).all()]


def refresh_watchlist(
    session_factory: SessionFactory,
    registry: Mapping[str, MarketplaceConnector],
    *,
    pricing: PricingConfig,
    now: Clock = utcnow,
    curation: CurationContext | None = None,
) -> list[RunSummary]:
    with session_factory() as session:
        grouped: dict[str, list[tuple[int, str]]] = defaultdict(list)
        for item, code in due_watchlist(session, now=now()):
            listing = session.get(Listing, item.listing_id)
            grouped[code].append((listing.marketplace_id, listing.external_id))

    summaries = []
    for code in sorted(grouped):
        connector = registry.get(code)
        if connector is None or Capability.GET_ITEM not in connector.capabilities:
            log.info("watchlist_skipped", marketplace=code, reason="sem conector com get_item")
            summaries.append(RunSummary(code, None, "watchlist", None, "skipped"))
            continue
        try:
            summaries.append(
                _refresh_marketplace(
                    session_factory, connector, grouped[code], pricing, now, curation
                )
            )
        except Exception:  # defesa em profundidade: nunca derruba os demais
            log.exception("watchlist_unhandled", marketplace=code)
            summaries.append(RunSummary(code, None, "watchlist", None, "failed", error_count=1))
    return summaries


def _refresh_marketplace(
    session_factory: SessionFactory,
    connector: MarketplaceConnector,
    items: list[tuple[int, str]],
    pricing: PricingConfig,
    now: Clock,
    curation: CurationContext | None = None,
) -> RunSummary:
    code = connector.marketplace
    marketplace_id = items[0][0]
    run_id = start_run(
        session_factory,
        marketplace_id=marketplace_id,
        kind="watchlist",
        data_origin=connector.data_origin,
        started_at=now(),
    )
    counters = RunCounters()
    status: RunStatus = "failed"
    hook = make_error_hook(session_factory, marketplace_id, run_id)
    token = current_error_hook.set(hook)
    try:
        raws: list[RawListing] = []
        for _mkt, external_id in items:
            try:
                raw = connector.get_item(external_id)
            except Exception as exc:
                counters.seen += 1
                if not is_recorded(exc):
                    counters.errors += 1
                    record_error_safely(
                        session_factory,
                        marketplace_id=marketplace_id,
                        run_id=run_id,
                        exc=exc,
                        operation="get_item",
                        context={"external_id": external_id},
                    )
                continue
            if raw is None:
                counters.seen += 1
                log.warning("watchlist_item_missing", marketplace=code, external_id=external_id)
                continue
            raws.append(raw)
        persist_items(
            session_factory,
            connector,
            raws,
            counters,
            marketplace_id=marketplace_id,
            run_id=run_id,
            pricing=pricing,
            now=now(),
            operation="normalize",
            curation=curation,
        )
        counters.errors += hook.count
        status = counters.status()
    except Exception as exc:
        counters.errors += hook.count + (0 if is_recorded(exc) else 1)
        if not is_recorded(exc):
            record_error_safely(
                session_factory,
                marketplace_id=marketplace_id,
                run_id=run_id,
                exc=exc,
                operation="watchlist",
                context={},
            )
        status = "failed"
    finally:
        current_error_hook.reset(token)
        try:
            finish_run(session_factory, run_id, counters, status, now())
        except Exception:
            log.exception("watchlist_run_not_finished", run_id=run_id)
    return RunSummary(
        code,
        None,
        "watchlist",
        run_id,
        status,
        items_seen=counters.seen,
        items_new=counters.new,
        error_count=counters.errors,
        decisions=dict(counters.decisions),
        curation_errors=counters.curation_errors,
    )
