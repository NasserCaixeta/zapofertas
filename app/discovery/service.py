"""Descoberta por (marketplace, categoria): conector → normalização → banco.

Cada chamada de `discover_category` é isolada: cria seu `CollectionRun` (commitado como
`running`), normaliza cada item em savepoint próprio e sempre finaliza o run com status
e contadores. Nenhuma exceção capturável escapa; falhas viram `IntegrationError`.
"""

import time
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Literal

import structlog
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.catalog.models import Category, Marketplace
from app.catalog.normalize import NormalizationError, normalize_listing
from app.catalog.seed import CategorySpec
from app.connectors.base import Capability, MarketplaceConnector, RawListing
from app.core.models_base import utcnow
from app.curation import service as curation_service
from app.curation.service import CurationContext
from app.discovery.errors import (
    current_error_hook,
    is_recorded,
    make_error_hook,
    record_integration_error,
)
from app.discovery.models import CollectionRun
from app.pricing.final_price import PricingConfig

log = structlog.get_logger(__name__)

RunStatus = Literal["succeeded", "partial", "failed", "skipped"]
SessionFactory = Callable[[], Session]
Clock = Callable[[], datetime]
DISCOVER_CAPABILITIES = frozenset({Capability.DISCOVER_DEALS, Capability.SEARCH})
# deadlock_detected, serialization_failure, lock_not_available (lock_timeout)
TRANSIENT_SQLSTATES = frozenset({"40P01", "40001", "55P03"})
ITEM_MAX_ATTEMPTS = 3
ITEM_RETRY_BACKOFF_S = 0.05
LOCK_TIMEOUT = "5s"


@dataclass(frozen=True)
class RunSummary:
    marketplace: str
    category: str | None
    kind: str
    run_id: int | None
    status: RunStatus
    items_seen: int = 0
    items_new: int = 0
    error_count: int = 0
    decisions: dict[str, int] = field(default_factory=dict)
    curation_errors: int = 0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class ItemMismatch(NormalizationError):
    """Item de outro marketplace/origem que não a do conector que o devolveu."""


@dataclass
class RunCounters:
    seen: int = 0
    new: int = 0
    saved: int = 0
    errors: int = 0
    decisions: Counter[str] = field(default_factory=Counter)
    curation_errors: int = 0

    def status(self) -> RunStatus:
        if self.errors == 0:
            return "succeeded"
        return "partial" if self.saved > 0 else "failed"


def marketplace_id_for(session: Session, code: str) -> int | None:
    return session.scalar(select(Marketplace.id).where(Marketplace.code == code))


def start_run(
    session_factory: SessionFactory,
    *,
    marketplace_id: int,
    kind: str,
    data_origin: str,
    started_at: datetime,
    category_id: int | None = None,
) -> int:
    with session_factory() as session:
        run = CollectionRun(
            marketplace_id=marketplace_id,
            kind=kind,
            status="running",
            category_id=category_id,
            data_origin=data_origin,
            started_at=started_at,
        )
        session.add(run)
        session.commit()
        return run.id


def finish_run(
    session_factory: SessionFactory,
    run_id: int,
    counters: RunCounters,
    status: RunStatus,
    finished_at: datetime,
) -> None:
    with session_factory() as session:
        session.execute(
            update(CollectionRun)
            .where(CollectionRun.id == run_id, CollectionRun.status == "running")
            .values(
                status=status,
                finished_at=finished_at,
                items_seen=counters.seen,
                items_new=counters.new,
                error_count=counters.errors,
            )
        )
        session.commit()


def record_error_safely(
    session_factory: SessionFactory,
    *,
    marketplace_id: int,
    run_id: int | None,
    exc: BaseException,
    operation: str,
    context: dict[str, Any],
) -> None:
    """Grava o erro em sessão própria; se nem isso funcionar (banco fora), só loga."""
    try:
        with session_factory() as session:
            record_integration_error(
                session,
                marketplace_id=marketplace_id,
                collection_run_id=run_id,
                exc=exc,
                operation=operation,
                context=context,
            )
            session.commit()
    except Exception:
        log.exception("integration_error_not_recorded", operation=operation, run_id=run_id)


def check_item(connector: MarketplaceConnector, raw: RawListing) -> None:
    if raw.marketplace != connector.marketplace or raw.data_origin != connector.data_origin:
        raise ItemMismatch(
            f"item {raw.marketplace}:{raw.external_id} ({raw.data_origin}) devolvido pelo "
            f"conector {connector.marketplace} ({connector.data_origin})"
        )


def is_transient_db_error(exc: BaseException) -> bool:
    """Deadlock, falha de serialização ou `lock_timeout`: vale tentar o item de novo."""
    return isinstance(exc, DBAPIError) and (
        getattr(exc.orig, "sqlstate", None) in TRANSIENT_SQLSTATES
    )


def persist_items(
    session_factory: SessionFactory,
    connector: MarketplaceConnector,
    raws: list[RawListing],
    counters: RunCounters,
    *,
    marketplace_id: int,
    run_id: int,
    pricing: PricingConfig,
    now: datetime,
    operation: str,
    fallback_category_slug: str | None = None,
    sleep: Callable[[float], None] = time.sleep,
    curation: CurationContext | None = None,
) -> None:
    """Uma transação por item (commit por item), com retry de erros transitórios.

    Transações curtas evitam deadlock entre lotes concorrentes que tocam os mesmos
    listings/identificadores em ordens diferentes; os contadores só somam o que foi
    efetivamente commitado. Erro de item vira `IntegrationError`.
    """
    with session_factory() as session:
        for raw in raws:
            counters.seen += 1
            for attempt in range(1, ITEM_MAX_ATTEMPTS + 1):
                try:
                    session.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
                    check_item(connector, raw)
                    result = normalize_listing(
                        session,
                        raw,
                        marketplace_id=marketplace_id,
                        pricing=pricing,
                        now=now,
                        collection_run_id=run_id,
                        fallback_category_slug=fallback_category_slug,
                    )
                    session.commit()
                    counters.saved += 1
                    counters.new += int(result.created)
                    if curation is not None:
                        evaluate_inline(session, result.snapshot_id, counters, curation, now)
                    break
                except (NormalizationError, SQLAlchemyError, ValueError) as exc:
                    session.rollback()
                    if is_transient_db_error(exc) and attempt < ITEM_MAX_ATTEMPTS:
                        log.info(
                            "item_retry",
                            external_id=raw.external_id,
                            attempt=attempt,
                            sqlstate=getattr(getattr(exc, "orig", None), "sqlstate", None),
                        )
                        sleep(ITEM_RETRY_BACKOFF_S * attempt)
                        continue
                    counters.errors += 1
                    record_integration_error(
                        session,
                        marketplace_id=marketplace_id,
                        collection_run_id=run_id,
                        exc=exc,
                        operation=operation,
                        context={"external_id": raw.external_id, "attempts": attempt},
                    )
                    session.commit()
                    break


def evaluate_inline(
    session: Session,
    snapshot_id: int,
    counters: RunCounters,
    curation: CurationContext,
    now: datetime,
) -> None:
    """Curadoria do snapshot recém-commitado, em transação própria.

    Falha aqui (bug, erro de banco) nunca desfaz o snapshot nem muda o status do run:
    só é logada e contada em `curation_errors`.
    """
    try:
        decision = curation_service.evaluate_snapshot(
            session, snapshot_id, config=curation.config, now=now, app_env=curation.app_env
        )
        session.commit()
        counters.decisions[decision.status] += 1
    except Exception:
        session.rollback()
        counters.curation_errors += 1
        log.exception("curation_failed", snapshot_id=snapshot_id)


def discover_category(
    session_factory: SessionFactory,
    connector: MarketplaceConnector,
    category: CategorySpec,
    *,
    pricing: PricingConfig,
    limit: int,
    now: Clock = utcnow,
    curation: CurationContext | None = None,
) -> RunSummary:
    code = connector.marketplace
    summary = {"marketplace": code, "category": category.slug, "kind": "discover"}
    if not connector.capabilities & DISCOVER_CAPABILITIES:
        log.info("discovery_skipped", marketplace=code, reason="sem discover/search")
        return RunSummary(**summary, run_id=None, status="skipped")

    try:
        with session_factory() as session:
            marketplace_id = marketplace_id_for(session, code)
            category_id = session.scalar(select(Category.id).where(Category.slug == category.slug))
        if marketplace_id is None:
            log.error("marketplace_not_seeded", marketplace=code)
            return RunSummary(**summary, run_id=None, status="failed", error_count=1)
        run_id = start_run(
            session_factory,
            marketplace_id=marketplace_id,
            kind="discover",
            data_origin=connector.data_origin,
            started_at=now(),
            category_id=category_id,
        )
    except Exception:
        log.exception("discovery_run_not_started", marketplace=code, category=category.slug)
        return RunSummary(**summary, run_id=None, status="failed", error_count=1)

    context = {"category": category.slug}
    counters = RunCounters()
    status: RunStatus = "failed"
    hook = make_error_hook(session_factory, marketplace_id, run_id, context)
    token = current_error_hook.set(hook)
    try:
        operation = "discover"
        try:
            raws = connector.discover(category, limit)
            operation = "normalize"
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
                fallback_category_slug=category.slug,
                curation=curation,
            )
            status = counters.status()
        except Exception as exc:
            if not is_recorded(exc):
                counters.errors += 1
                record_error_safely(
                    session_factory,
                    marketplace_id=marketplace_id,
                    run_id=run_id,
                    exc=exc,
                    operation=operation,
                    context=context,
                )
            status = "failed"
    finally:
        current_error_hook.reset(token)
        counters.errors += hook.count
        try:
            finish_run(session_factory, run_id, counters, status, now())
        except Exception:
            log.exception("discovery_run_not_finished", run_id=run_id)

    log.info(
        "discovery_run_finished",
        marketplace=code,
        category=category.slug,
        run_id=run_id,
        status=status,
        items_seen=counters.seen,
        items_new=counters.new,
        error_count=counters.errors,
    )
    return RunSummary(
        **summary,
        run_id=run_id,
        status=status,
        items_seen=counters.seen,
        items_new=counters.new,
        error_count=counters.errors,
        decisions=dict(counters.decisions),
        curation_errors=counters.curation_errors,
    )


def active_categories(session: Session) -> list[CategorySpec]:
    rows = session.scalars(
        select(Category).where(Category.active.is_(True)).order_by(Category.slug)
    )
    return [CategorySpec(slug=c.slug, name=c.name, config=c.config or {}) for c in rows]


def discover_all(
    session_factory: SessionFactory,
    registry: Mapping[str, MarketplaceConnector],
    *,
    pricing: PricingConfig,
    limit: int,
    categories: list[CategorySpec] | None = None,
    now: Clock = utcnow,
    curation: CurationContext | None = None,
) -> list[RunSummary]:
    if categories is None:
        with session_factory() as session:
            categories = active_categories(session)
    summaries: list[RunSummary] = []
    for code in sorted(registry):
        for category in categories:
            try:
                summaries.append(
                    discover_category(
                        session_factory,
                        registry[code],
                        category,
                        pricing=pricing,
                        limit=limit,
                        now=now,
                        curation=curation,
                    )
                )
            except Exception:  # defesa em profundidade: nunca derruba os demais
                log.exception("discovery_unhandled", marketplace=code, category=category.slug)
                summaries.append(
                    RunSummary(code, category.slug, "discover", None, "failed", error_count=1)
                )
    return summaries
