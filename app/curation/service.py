"""Avaliação de um snapshot: fatos do banco → gates/score/confiança → `deal` + `deal_score`.

Idempotente: `deal.snapshot_id` é UNIQUE; o deal é criado como `candidate` (ON CONFLICT DO
NOTHING), travado com `FOR UPDATE` e atualizado com a decisão. Deals `published`/`expired`
(fase 5) nunca são reabertos. Faz `flush`, nunca `commit` (o chamador controla a transação).

Superação (contrato com a fase 5): avaliações do mesmo listing são serializadas por
`SELECT ... FOR UPDATE` na linha do listing. Ao avaliar um snapshot, os deals não terminais
(`candidate`/`review`/`approved`) de snapshots ANTERIORES do listing viram `expired` com o
motivo `superseded`; se já existe deal de um snapshot POSTERIOR, o próprio deal avaliado
nasce `expired`/`superseded`. Assim há no máximo um deal "vivo" por listing: o do último
snapshot avaliado.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select, text, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.catalog.models import Category, Listing, Marketplace, Seller
from app.curation.confidence import compute_confidence
from app.curation.config import CategoryRules, ScoringConfig
from app.curation.decision import decide
from app.curation.facts import SnapshotFacts
from app.curation.gates import check_approval_blockers, check_gates
from app.curation.models import Coupon, Deal, DealScore
from app.curation.reasons import Reason
from app.curation.score import score_components, total_score
from app.pricing.coupons import apply_coupon
from app.pricing.models import PriceSnapshot
from app.pricing.stats import price_stats

TERMINAL_STATUSES = frozenset({"published", "expired"})

_EXPIRE_OLDER = text(
    """
    UPDATE deal d
       SET status = 'expired',
           rejection_reasons = array_append(d.rejection_reasons, 'superseded')
      FROM price_snapshot s
     WHERE s.id = d.snapshot_id
       AND d.listing_id = :listing_id
       AND d.id <> :deal_id
       AND d.status IN ('candidate', 'review', 'approved')
       AND (s.observed_at, s.id) < (:observed_at, :snapshot_id)
    """
)


class SnapshotNotFound(LookupError):
    """`price_snapshot` inexistente."""


@dataclass(frozen=True)
class CurationContext:
    """O que o pipeline precisa para avaliar inline."""

    config: ScoringConfig
    app_env: str


@dataclass(frozen=True)
class DealDecision:
    deal_id: int
    snapshot_id: int
    status: str
    score: int | None
    confidence: Decimal | None
    reasons: tuple[str, ...]
    scoring_version: str | None
    reevaluated: bool = True


def _peer_prices(
    session: Session, snap: PriceSnapshot, listing: Listing, cfg: ScoringConfig
) -> tuple[Decimal, ...]:
    """Último snapshot de cada outro listing do produto (mesma origem) na janela; só disponíveis."""
    if listing.product_id is None:
        return ()
    since = snap.observed_at - timedelta(hours=cfg.components.cross_listing.max_age_hours)
    latest = (
        select(
            PriceSnapshot.listing_id,
            PriceSnapshot.available,
            func.coalesce(PriceSnapshot.final_price, PriceSnapshot.price).label("p"),
        )
        .join(Listing, Listing.id == PriceSnapshot.listing_id)
        .where(
            Listing.product_id == listing.product_id,
            Listing.id != listing.id,
            Listing.data_origin == listing.data_origin,
            PriceSnapshot.observed_at >= since,
            PriceSnapshot.observed_at <= snap.observed_at,
        )
        .distinct(PriceSnapshot.listing_id)
        .order_by(
            PriceSnapshot.listing_id, PriceSnapshot.observed_at.desc(), PriceSnapshot.id.desc()
        )
    )
    return tuple(row.p for row in session.execute(latest) if row.available)


def _coupon_still_valid(
    session: Session, snap: PriceSnapshot, listing: Listing, now: datetime
) -> bool | None:
    """Algum cupom público, da mesma origem, vigente em `now` reproduz `price_with_coupon`?

    None = sem cupom aplicado no snapshot.
    """
    if snap.price_with_coupon is None:
        return None
    coupons = session.scalars(
        select(Coupon).where(
            Coupon.marketplace_id == listing.marketplace_id,
            Coupon.is_public.is_(True),
            Coupon.data_origin == listing.data_origin,
            or_(Coupon.listing_id.is_(None), Coupon.listing_id == listing.id),
            or_(Coupon.valid_from.is_(None), Coupon.valid_from <= now),
            or_(Coupon.valid_until.is_(None), Coupon.valid_until > now),
        )
    )
    return any(apply_coupon(snap.price, c) == snap.price_with_coupon for c in coupons)


def load_facts(
    session: Session, snapshot_id: int, *, config: ScoringConfig, now: datetime
) -> tuple[SnapshotFacts, CategoryRules]:
    row = session.execute(
        select(PriceSnapshot, Listing, Marketplace.code, Category, Seller)
        .join(Listing, Listing.id == PriceSnapshot.listing_id)
        .join(Marketplace, Marketplace.id == Listing.marketplace_id)
        .outerjoin(Category, Category.id == Listing.category_id)
        .outerjoin(Seller, Seller.id == Listing.seller_id)
        .where(PriceSnapshot.id == snapshot_id)
    ).first()
    if row is None:
        raise SnapshotNotFound(f"price_snapshot {snapshot_id} não existe")
    snap, listing, code, category, seller = row

    history = price_stats(session, listing.id, now=snap.observed_at, until=snap.observed_at)
    rules = config.for_category(
        category.slug if category else None, category.config if category else None
    )
    facts = SnapshotFacts(
        snapshot_id=snap.id,
        listing_id=listing.id,
        marketplace=code,
        title=listing.title,
        category_slug=category.slug if category else None,
        category_active=bool(category and category.active),
        data_origin=snap.data_origin,
        source=snap.source,
        observed_at=snap.observed_at,
        available=snap.available,
        price=snap.price,
        price_with_coupon=snap.price_with_coupon,
        list_price=snap.list_price,
        shipping_cost=snap.shipping_cost,
        international=snap.estimated_taxes is not None,
        comparable_price=snap.final_price if snap.final_price is not None else snap.price,
        rating=snap.rating,
        rating_count=snap.rating_count,
        sold_count=snap.sold_count,
        seller_known=seller is not None,
        seller_official=bool(seller and seller.is_official_store),
        seller_reputation=seller.reputation_score if seller else None,
        coupon_still_valid=_coupon_still_valid(session, snap, listing, now),
        product_id=listing.product_id,
        peer_prices=_peer_prices(session, snap, listing, config),
        history=history,
    )
    return facts, rules


def _s(value: Any) -> Any:
    return str(value) if isinstance(value, Decimal) else value


def _inputs(facts: SnapshotFacts) -> dict[str, Any]:
    h = facts.history
    return {
        "comparable_price": _s(facts.comparable_price),
        "item_price": _s(facts.item_price),
        "list_price": _s(facts.list_price),
        "shipping_cost": _s(facts.shipping_cost),
        "international": facts.international,
        "median_30d": _s(h.median_30d),
        "median_90d": _s(h.median_90d),
        "min_price": _s(h.min_price),
        "history_snapshots": h.snapshot_count,
        "history_days": h.history_days,
        "product_id": facts.product_id,
        "peer_prices": [_s(p) for p in facts.peer_prices],
        "category": facts.category_slug,
    }


def evaluate_snapshot(
    session: Session,
    snapshot_id: int,
    *,
    config: ScoringConfig,
    now: datetime,
    app_env: str,
) -> DealDecision:
    facts, rules = load_facts(session, snapshot_id, config=config, now=now)
    # Serializa avaliações do mesmo listing (superação sem corrida).
    session.execute(select(Listing.id).where(Listing.id == facts.listing_id).with_for_update())

    session.execute(
        pg_insert(Deal)
        .values(
            snapshot_id=facts.snapshot_id,
            listing_id=facts.listing_id,
            status="candidate",
            data_origin=facts.data_origin,
        )
        .on_conflict_do_nothing(index_elements=[Deal.snapshot_id])
    )
    deal = session.scalars(
        select(Deal)
        .where(Deal.snapshot_id == facts.snapshot_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()
    if deal.status in TERMINAL_STATUSES:
        return DealDecision(
            deal_id=deal.id,
            snapshot_id=deal.snapshot_id,
            status=deal.status,
            score=deal.score,
            confidence=deal.confidence,
            reasons=tuple(deal.rejection_reasons or ()),
            scoring_version=deal.scoring_version,
            reevaluated=False,
        )

    gates = check_gates(facts, rules, config, now=now, app_env=app_env)
    blockers = check_approval_blockers(facts, rules, config)
    components = score_components(facts, rules, config)
    score = total_score(components, rules.weights)
    confidence = compute_confidence(facts, config, now=now, app_env=app_env)
    status, reasons = decide(
        gates=gates,
        score=score,
        confidence=confidence.total,
        history_snapshots=facts.history.snapshot_count,
        history_days=facts.history.history_days,
        cfg=config,
        blockers=blockers,
    )
    reason_codes = [r.value for r in reasons]
    final_status: str = status
    newer = session.scalar(
        select(func.count())
        .select_from(Deal)
        .join(PriceSnapshot, PriceSnapshot.id == Deal.snapshot_id)
        .where(
            Deal.listing_id == facts.listing_id,
            Deal.id != deal.id,
            tuple_(PriceSnapshot.observed_at, PriceSnapshot.id)
            > tuple_(facts.observed_at, facts.snapshot_id),
        )
    )
    if newer:
        final_status = "expired"
        reason_codes.append(Reason.SUPERSEDED.value)
    else:
        session.execute(
            _EXPIRE_OLDER,
            {
                "listing_id": facts.listing_id,
                "deal_id": deal.id,
                "observed_at": facts.observed_at,
                "snapshot_id": facts.snapshot_id,
            },
        )

    deal.status = final_status
    deal.rejection_reasons = reason_codes
    deal.score = score
    deal.confidence = confidence.total
    deal.scoring_version = config.version
    deal.evaluated_at = now

    breakdown_components = {
        "decision": status,
        "decision_reasons": [reason.value for reason in reasons],
        "score": {k: str(v) for k, v in components.items()},
        "confidence": {k: str(v) for k, v in confidence.components.items()},
        "confidence_source_factor": str(confidence.source_factor),
        "inputs": _inputs(facts),
    }
    breakdown_weights = {
        "score": dict(rules.weights),
        "confidence": {k: str(v) for k, v in config.confidence.weights.items()},
    }
    breakdown = session.get(DealScore, deal.id, populate_existing=True)
    if breakdown is None:
        session.add(
            DealScore(
                deal_id=deal.id,
                components=breakdown_components,
                weights=breakdown_weights,
                total=score,
            )
        )
    else:
        breakdown.components = breakdown_components
        breakdown.weights = breakdown_weights
        breakdown.total = score
    session.flush()
    return DealDecision(
        deal_id=deal.id,
        snapshot_id=facts.snapshot_id,
        status=final_status,
        score=score,
        confidence=confidence.total,
        reasons=tuple(reason_codes),
        scoring_version=config.version,
    )
