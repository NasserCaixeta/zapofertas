"""Cupons públicos aplicáveis ao preço comparável (design §8)."""

from datetime import datetime
from decimal import Decimal

import structlog
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.curation.models import Coupon
from app.pricing.final_price import quantize_money

log = structlog.get_logger(__name__)


def find_public_coupon(
    session: Session,
    *,
    marketplace_id: int,
    listing_id: int,
    code: str,
    now: datetime,
    data_origin: str | None = None,
) -> Coupon | None:
    """Cupom público, vigente em `now`, do marketplace e do listing (ou geral).

    Com `data_origin`, só cupons da mesma origem (cupom mock nunca altera preço real).
    """
    stmt = (
        select(Coupon)
        .where(
            Coupon.marketplace_id == marketplace_id,
            Coupon.code == code,
            Coupon.is_public.is_(True),
            or_(Coupon.listing_id.is_(None), Coupon.listing_id == listing_id),
            or_(Coupon.valid_from.is_(None), Coupon.valid_from <= now),
            or_(Coupon.valid_until.is_(None), Coupon.valid_until > now),
            *([Coupon.data_origin == data_origin] if data_origin is not None else []),
        )
        .order_by(Coupon.listing_id.is_(None), Coupon.id.desc())  # específico do listing antes
        .limit(1)
    )
    return session.scalars(stmt).first()


def apply_coupon(price: Decimal, coupon: Coupon) -> Decimal | None:
    """Preço com cupom, ou `None` se o cupom não se aplica (pedido mínimo, sem desconto)."""
    if coupon.min_order is not None and price < coupon.min_order:
        return None
    value, pct = coupon.discount_value, coupon.discount_pct
    if (value is not None and value < 0) or (pct is not None and not 0 <= pct <= 100):
        return _invalid(coupon, price, "desconto fora da faixa")
    if value is not None and value > 0:
        discounted = price - value
    elif pct is not None and pct > 0:
        discounted = price * (1 - pct / 100)
    else:
        return None
    discounted = quantize_money(discounted)
    if discounted <= 0:
        return _invalid(coupon, price, "cupom zeraria o preço")
    return discounted


def _invalid(coupon: Coupon, price: Decimal, reason: str) -> None:
    """Cupom inconsistente não é aplicado (melhor perder o desconto que publicar R$ 0,01)."""
    log.warning(
        "coupon_invalid",
        coupon_id=coupon.id,
        code=coupon.code,
        price=str(price),
        discount_value=str(coupon.discount_value),
        discount_pct=str(coupon.discount_pct),
        reason=reason,
    )
    return None
