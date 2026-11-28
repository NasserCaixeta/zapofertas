"""Normalização de `RawListing` → seller, listing, produto e snapshot de preço.

Upserts via `INSERT ... ON CONFLICT` (seguros sob concorrência); o snapshot é sempre
novo (histórico append-only). Faz `flush`, nunca `commit`: o chamador controla a
transação (o serviço de discovery usa um savepoint por item).
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import structlog
from sqlalchemy import and_, func, literal_column, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.catalog.identifiers import strong_identifiers
from app.catalog.models import Category, Listing, Product, ProductIdentifier, Seller
from app.connectors.base import RawListing
from app.pricing.coupons import apply_coupon, find_public_coupon
from app.pricing.final_price import PricingConfig, compute_final_price, quantize_money
from app.pricing.models import PriceSnapshot

log = structlog.get_logger(__name__)


class NormalizationError(Exception):
    """Item não pode ser persistido (o lote continua)."""


class OriginMismatch(NormalizationError):
    """`data_origin` do item difere do listing já gravado (origem é imutável)."""


class UnsupportedCurrency(NormalizationError):
    """Moeda sem conversão configurada."""


@dataclass(frozen=True)
class NormalizeResult:
    listing_id: int
    snapshot_id: int
    product_id: int | None
    created: bool


def normalize_listing(
    session: Session,
    raw: RawListing,
    *,
    marketplace_id: int,
    pricing: PricingConfig,
    now: datetime,
    collection_run_id: int | None = None,
    fallback_category_slug: str | None = None,
) -> NormalizeResult:
    price, list_price, shipping = _amounts_in_brl(raw, pricing)

    existing = session.execute(
        select(Listing.id, Listing.data_origin).where(
            Listing.marketplace_id == marketplace_id, Listing.external_id == raw.external_id
        )
    ).first()
    if existing is not None and existing.data_origin != raw.data_origin:
        raise OriginMismatch(
            f"{raw.marketplace}:{raw.external_id} gravado como {existing.data_origin!r}, "
            f"recebido {raw.data_origin!r}"
        )

    seller_id = _upsert_seller(session, raw, marketplace_id)
    # A categoria pedida na descoberta tem precedência sobre o palpite do conector.
    category_id = _resolve_category(session, fallback_category_slug, raw.category_hint)
    product_id = _match_product(session, raw, category_id)

    values: dict[str, Any] = {
        "marketplace_id": marketplace_id,
        "external_id": raw.external_id,
        "canonical_url": str(raw.canonical_url),
        "title": raw.title,
        "image_url": str(raw.image_url) if raw.image_url else None,
        "seller_id": seller_id,
        "product_id": product_id,
        "category_id": category_id,
        "data_origin": raw.data_origin,
        "first_seen_at": now,
        "last_seen_at": now,
    }
    stmt = pg_insert(Listing).values(**values)
    excluded = stmt.excluded
    listing_id, inserted = session.execute(
        stmt.on_conflict_do_update(
            index_elements=[Listing.marketplace_id, Listing.external_id],
            set_={
                "canonical_url": excluded.canonical_url,
                "title": excluded.title,
                "image_url": excluded.image_url,
                "seller_id": func.coalesce(excluded.seller_id, Listing.seller_id),
                "product_id": func.coalesce(excluded.product_id, Listing.product_id),
                "category_id": func.coalesce(excluded.category_id, Listing.category_id),
                "last_seen_at": excluded.last_seen_at,
            },
        ).returning(Listing.id, literal_column("(xmax = 0)"))
    ).one()

    price_with_coupon = None
    applied_coupon: str | None = None
    if raw.coupon_code:
        coupon = find_public_coupon(
            session,
            marketplace_id=marketplace_id,
            listing_id=listing_id,
            code=raw.coupon_code,
            now=now,
            data_origin=raw.data_origin,
        )
        if coupon is not None:
            price_with_coupon = apply_coupon(price, coupon)
            if price_with_coupon is not None:
                applied_coupon = coupon.code

    breakdown = compute_final_price(
        price=price,
        price_with_coupon=price_with_coupon,
        shipping_cost=shipping,
        international=raw.international,
        cfg=pricing,
        customs_value_usd=_customs_value_usd(raw, price_with_coupon),
    )
    snapshot = PriceSnapshot(
        listing_id=listing_id,
        observed_at=now,
        list_price=list_price,
        price=price,
        price_with_coupon=price_with_coupon,
        shipping_cost=shipping,
        estimated_taxes=breakdown.estimated_taxes,
        final_price=breakdown.final_price,
        currency="BRL",
        available=raw.available,
        rating=raw.rating,
        rating_count=raw.rating_count,
        sold_count=raw.sold_count,
        source="mock" if raw.data_origin == "mock" else "api",
        data_origin=raw.data_origin,
        collection_run_id=collection_run_id,
        raw=jsonable(raw.raw),
        coupon_code=applied_coupon,
        conditions=list(dict.fromkeys(raw.conditions)),
    )
    session.add(snapshot)
    session.flush()
    return NormalizeResult(
        listing_id=listing_id,
        snapshot_id=snapshot.id,
        product_id=product_id,
        created=bool(inserted),  # xmax = 0 → linha inserida (não atualizada) por este upsert
    )


def _customs_value_usd(raw: RawListing, price_with_coupon: Decimal | None) -> Decimal | None:
    """Valor aduaneiro em USD original (faixa de US$ 50 sem erro de conversão).

    Só quando o item veio em USD e sem cupom (o cupom é em BRL): nos demais casos a
    faixa usa a conversão arredondada a centavos.
    """
    if (raw.currency or "").upper() != "USD" or price_with_coupon is not None:
        return None
    return raw.price + (raw.shipping_cost or Decimal("0"))


def _amounts_in_brl(
    raw: RawListing, pricing: PricingConfig
) -> tuple[Decimal, Decimal | None, Decimal | None]:
    currency = (raw.currency or "BRL").upper()
    if currency == "BRL":
        rate = None
    elif currency == "USD":
        rate = pricing.usd_brl
    else:
        raise UnsupportedCurrency(f"{raw.marketplace}:{raw.external_id} moeda {currency!r}")

    def conv(value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        return quantize_money(value * rate) if rate is not None else quantize_money(value)

    return conv(raw.price), conv(raw.list_price), conv(raw.shipping_cost)  # type: ignore[return-value]


def _upsert_seller(session: Session, raw: RawListing, marketplace_id: int) -> int | None:
    if not raw.seller_external_id:
        return None
    stmt = pg_insert(Seller).values(
        marketplace_id=marketplace_id,
        external_id=raw.seller_external_id,
        name=raw.seller_name or raw.seller_external_id,
        is_official_store=bool(raw.seller_is_official),
        data_origin=raw.data_origin,
    )
    updates: dict[str, Any] = {"external_id": stmt.excluded.external_id}  # no-op p/ RETURNING
    if raw.seller_name:
        updates["name"] = stmt.excluded.name
    if raw.seller_is_official is not None:
        updates["is_official_store"] = stmt.excluded.is_official_store
    row = session.execute(
        stmt.on_conflict_do_update(
            index_elements=[Seller.marketplace_id, Seller.external_id], set_=updates
        ).returning(Seller.id, Seller.data_origin)
    ).one()
    if row.data_origin != raw.data_origin:
        log.warning("seller_origin_mismatch", seller_id=row.id, marketplace=raw.marketplace)
        return None
    return row.id


def _resolve_category(session: Session, *slugs: str | None) -> int | None:
    """Primeira categoria existente, na ordem dada."""
    for slug in slugs:
        if slug:
            category_id = session.scalar(select(Category.id).where(Category.slug == slug))
            if category_id is not None:
                return category_id
    return None


def _match_product(session: Session, raw: RawListing, category_id: int | None) -> int | None:
    ids = strong_identifiers(raw.identifiers)
    if not ids:
        return None
    for _attempt in range(2):
        rows = session.execute(
            select(ProductIdentifier.type, ProductIdentifier.product_id).where(
                or_(
                    *(
                        and_(ProductIdentifier.type == t, ProductIdentifier.value == v)
                        for t, v in ids.items()
                    )
                )
            )
        ).all()
        if rows:
            product_ids = {r.product_id for r in rows}
            product_id = min(product_ids)
            if len(product_ids) > 1:
                log.warning(
                    "product_identifier_conflict",
                    product_ids=sorted(product_ids),
                    marketplace=raw.marketplace,
                    external_id=raw.external_id,
                )
            known = {r.type for r in rows}
            for id_type, value in ids.items():
                if id_type not in known:
                    _insert_identifier(session, product_id, id_type, value)
            return product_id

        nested = session.begin_nested()
        product = Product(canonical_name=raw.title[:500], brand=None, category_id=category_id)
        session.add(product)
        session.flush()
        if all(_insert_identifier(session, product.id, t, v) for t, v in ids.items()):
            nested.commit()
            return product.id
        nested.rollback()  # corrida: outro processo registrou o identificador; reconsulta
    return None


def _insert_identifier(session: Session, product_id: int, id_type: str, value: str) -> bool:
    inserted = session.execute(
        pg_insert(ProductIdentifier)
        .values(product_id=product_id, type=id_type, value=value)
        .on_conflict_do_nothing(index_elements=[ProductIdentifier.type, ProductIdentifier.value])
        .returning(ProductIdentifier.id)
    ).scalar_one_or_none()
    return inserted is not None


def jsonable(value: Any) -> Any:
    """Payload bruto → JSON: `Decimal` vira string (texto exato, nunca float)."""
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [jsonable(v) for v in value]
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    return value
