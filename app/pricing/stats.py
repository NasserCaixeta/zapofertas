"""Estatísticas de histórico de preço por listing (insumo do Deal Score, fase 4).

Preço comparável = `COALESCE(final_price, price)`. Só snapshots `available = true`
entram (preço de item indisponível não é oferta real). Medianas calculadas em Python
com `Decimal` (o `percentile_cont` do Postgres devolve double precision).
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from statistics import median

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.pricing.final_price import quantize_money
from app.pricing.models import PriceSnapshot


@dataclass(frozen=True)
class PriceStats:
    listing_id: int
    snapshot_count: int
    history_days: int
    first_observed_at: datetime | None
    last_observed_at: datetime | None
    min_price: Decimal | None
    median_30d: Decimal | None
    median_90d: Decimal | None


def _median(values: list[Decimal]) -> Decimal | None:
    return quantize_money(median(values)) if values else None


def price_stats(
    session: Session, listing_id: int, *, now: datetime, until: datetime | None = None
) -> PriceStats:
    """`until` (exclusivo) limita o histórico, p.ex. ao anterior do snapshot avaliado."""
    comparable = func.coalesce(PriceSnapshot.final_price, PriceSnapshot.price)
    filters = [PriceSnapshot.listing_id == listing_id, PriceSnapshot.available.is_(True)]
    if until is not None:
        filters.append(PriceSnapshot.observed_at < until)

    count, first, last, minimum = session.execute(
        select(
            func.count(),
            func.min(PriceSnapshot.observed_at),
            func.max(PriceSnapshot.observed_at),
            func.min(comparable),
        ).where(*filters)
    ).one()

    since_90 = now - timedelta(days=90)
    since_30 = now - timedelta(days=30)
    recent = session.execute(
        select(PriceSnapshot.observed_at, comparable).where(
            *filters, PriceSnapshot.observed_at >= since_90
        )
    ).all()
    prices_90 = [p for _, p in recent]
    prices_30 = [p for observed, p in recent if observed >= since_30]

    return PriceStats(
        listing_id=listing_id,
        snapshot_count=count,
        history_days=(last - first).days if count else 0,
        first_observed_at=first,
        last_observed_at=last,
        min_price=minimum,
        median_30d=_median(prices_30),
        median_90d=_median(prices_90),
    )
