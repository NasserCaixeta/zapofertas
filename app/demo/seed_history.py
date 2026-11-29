"""Adiciona histórico sintético a anúncios mock para demonstrar o dry-run local."""

import argparse
import sys
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from pydantic import ValidationError
from sqlalchemy import Text, cast, func, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session, aliased

from app.catalog.models import Listing
from app.core.config import Settings, get_settings
from app.core.db import get_sessionmaker
from app.core.models_base import utcnow
from app.curation.models import Deal
from app.pricing.final_price import quantize_money
from app.pricing.models import PriceSnapshot

REVIEW_REASONS = frozenset(
    {"insufficient_history", "insufficient_history_days", "low_confidence", "score_below_auto"}
)
SYNTHETIC_MARKER = {"synthetic": True}
DEFAULT_MARKUP = Decimal("1.55")


def seed_history(
    session: Session,
    *,
    listing_ids: Sequence[int] | None,
    limit: int,
    days: int,
    count: int,
    markup: Decimal,
    now: datetime,
) -> list[int]:
    if limit < 1 or count < 3 or days < 8 or not markup.is_finite() or markup <= 1:
        raise ValueError("use limit ≥ 1, count ≥ 3, days ≥ 8 e markup finito > 1")
    newer = aliased(PriceSnapshot)
    latest_snapshot_id = (
        select(newer.id)
        .where(newer.listing_id == Listing.id)
        .order_by(newer.observed_at.desc(), newer.id.desc())
        .limit(1)
        .correlate(Listing)
        .scalar_subquery()
    )
    synthetic_exists = (
        select(PriceSnapshot.id)
        .where(
            PriceSnapshot.listing_id == Listing.id,
            PriceSnapshot.raw.contains(SYNTHETIC_MARKER),
        )
        .correlate(Listing)
        .exists()
    )
    candidates = (
        select(Listing.id)
        .join(Deal, Deal.snapshot_id == latest_snapshot_id)
        .where(
            Listing.data_origin == "mock",
            Deal.data_origin == "mock",
            Deal.status == "review",
            cast(Deal.rejection_reasons, ARRAY(Text)).contained_by(sorted(REVIEW_REASONS)),
            ~synthetic_exists,
        )
        .order_by(Listing.id)
        .limit(limit)
        .with_for_update(of=Listing)
    )
    if listing_ids is not None:
        candidates = candidates.where(Listing.id.in_(listing_ids))
    touched = []
    for listing_id in session.scalars(candidates):
        # Nova leitura sob lock, para chamadas simultâneas e normalização concorrente.
        rows = select(PriceSnapshot).where(PriceSnapshot.listing_id == listing_id)
        if session.scalar(rows.where(PriceSnapshot.raw.contains(SYNTHETIC_MARKER)).limit(1)):
            continue
        snap = session.scalars(
            rows.order_by(PriceSnapshot.observed_at.desc(), PriceSnapshot.id.desc()).limit(1)
        ).one()
        deal = session.scalar(select(Deal).where(Deal.snapshot_id == snap.id))
        if (
            deal is None
            or deal.status != "review"
            or not set(deal.rejection_reasons) <= REVIEW_REASONS
            or snap.observed_at > now
        ):
            continue
        first = session.scalar(
            select(func.min(PriceSnapshot.observed_at)).where(
                PriceSnapshot.listing_id == listing_id
            )
        )
        price = quantize_money((snap.final_price or snap.price) * markup)
        for index in range(count):
            session.add(
                PriceSnapshot(
                    listing_id=listing_id,
                    observed_at=first
                    - timedelta(days=days)
                    + timedelta(days=days - 1) * index / (count - 1),
                    price=price,
                    final_price=price,
                    currency=snap.currency,
                    available=True,
                    source="mock",
                    data_origin="mock",
                    raw={**SYNTHETIC_MARKER, "generated_by": "app.demo.seed_history"},
                )
            )
        touched.append(listing_id)
    session.flush()
    return touched


def main(
    argv: list[str] | None = None,
    *,
    session_factory: Callable[[], Session] | None = None,
    settings: Settings | None = None,
) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.demo.seed_history", description=__doc__)
    parser.add_argument("--listing-id", type=int, action="append", dest="listing_ids")
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--days", type=int, default=21)
    parser.add_argument("--count", type=int, default=12)
    parser.add_argument("--markup", default=str(DEFAULT_MARKUP))
    args = parser.parse_args(argv)
    try:
        settings = settings if settings is not None else get_settings()
    except ValidationError:
        print("Erro na configuração da aplicação.", file=sys.stderr)
        return 2
    if settings.app_env not in {"local", "test"}:
        print("Histórico sintético disponível somente em APP_ENV local/test.", file=sys.stderr)
        return 2
    factory = session_factory if session_factory is not None else get_sessionmaker()
    try:
        with factory() as session:
            touched = seed_history(
                session,
                listing_ids=args.listing_ids,
                limit=args.limit,
                days=args.days,
                count=args.count,
                markup=Decimal(args.markup),
                now=utcnow(),
            )
            session.commit()
    except (ValueError, InvalidOperation) as exc:
        print(f"Parâmetros inválidos: {exc}", file=sys.stderr)
        return 2
    snapshot_count = len(touched) * args.count
    print(f"Histórico sintético inserido em {len(touched)} anúncios ({snapshot_count} snapshots).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
