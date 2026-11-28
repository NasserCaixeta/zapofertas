"""Cupons públicos aplicáveis ao preço comparável (design §8)."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.curation.models import Coupon
from app.pricing.final_price import CENT, quantize_money


def find_public_coupon(
    session: Session, *, marketplace_id: int, listing_id: int, code: str, now: datetime
) -> Coupon | None:
    """Cupom público, vigente em `now`, do marketplace e do listing (ou geral)."""
    stmt = (
        select(Coupon)
        .where(
            Coupon.marketplace_id == marketplace_id,
            Coupon.code == code,
            Coupon.is_public.is_(True),
            or_(Coupon.listing_id.is_(None), Coupon.listing_id == listing_id),
            or_(Coupon.valid_from.is_(None), Coupon.valid_from <= now),
            or_(Coupon.valid_until.is_(None), Coupon.valid_until > now),
        )
        .order_by(Coupon.listing_id.is_(None), Coupon.id.desc())  # específico do listing antes
        .limit(1)
    )
    return session.scalars(stmt).first()


def apply_coupon(price: Decimal, coupon: Coupon) -> Decimal | None:
    """Preço com cupom, ou `None` se o cupom não se aplica (pedido mínimo, sem desconto)."""
    if coupon.min_order is not None and price < coupon.min_order:
        return None
    if coupon.discount_value is not None and coupon.discount_value > 0:
        discounted = price - coupon.discount_value
    elif coupon.discount_pct is not None and coupon.discount_pct > 0:
        discounted = price * (1 - coupon.discount_pct / 100)
    else:
        return None
    return max(quantize_money(discounted), CENT)
