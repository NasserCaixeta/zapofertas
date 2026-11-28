"""Helpers de banco para os testes da curadoria."""

from datetime import timedelta
from decimal import Decimal

from app.catalog.models import Category, Listing, Marketplace, Product, Seller
from app.core.models_base import utcnow
from app.pricing.models import PriceSnapshot

NOW = utcnow().replace(microsecond=0)


def mk_category(db_session, slug="placas-de-video", **config) -> Category:
    cfg = {"min_sane_price": "400.00", "accessory_blocklist": ["suporte"], **config}
    category = Category(slug=slug, name=slug, config=cfg)
    db_session.add(category)
    db_session.flush()
    return category


def mk_listing(
    db_session,
    marketplace: Marketplace,
    category: Category | None,
    external_id: str = "L1",
    *,
    title: str = "Placa de Vídeo RTX 4070 Super",
    official: bool | None = True,
    product: Product | None = None,
    data_origin: str = "real",
) -> Listing:
    seller = None
    if official is not None:
        seller = Seller(
            marketplace_id=marketplace.id,
            external_id=f"S-{external_id}",
            name="Loja",
            is_official_store=official,
            data_origin=data_origin,
        )
        db_session.add(seller)
        db_session.flush()
    listing = Listing(
        marketplace_id=marketplace.id,
        external_id=external_id,
        canonical_url=f"https://example.com/{external_id}",
        title=title,
        seller_id=seller.id if seller else None,
        product_id=product.id if product else None,
        category_id=category.id if category else None,
        data_origin=data_origin,
        first_seen_at=NOW,
        last_seen_at=NOW,
    )
    db_session.add(listing)
    db_session.flush()
    return listing


def mk_snapshot(
    db_session,
    listing: Listing,
    price: str,
    *,
    at=None,
    shipping: str | None = "0.00",
    taxes: str | None = None,
    coupon_price: str | None = None,
    available: bool = True,
    rating: str | None = "4.80",
    rating_count: int | None = 500,
    data_origin: str | None = None,
) -> PriceSnapshot:
    base = Decimal(coupon_price or price)
    ship = Decimal(shipping) if shipping is not None else None
    final = base + (ship or 0) + (Decimal(taxes) if taxes else 0)
    origin = data_origin or listing.data_origin
    snap = PriceSnapshot(
        listing_id=listing.id,
        observed_at=at or NOW,
        price=Decimal(price),
        price_with_coupon=Decimal(coupon_price) if coupon_price else None,
        shipping_cost=ship,
        estimated_taxes=Decimal(taxes) if taxes else None,
        final_price=final,
        available=available,
        rating=Decimal(rating) if rating else None,
        rating_count=rating_count,
        source="mock" if origin == "mock" else "api",
        data_origin=origin,
    )
    db_session.add(snap)
    db_session.flush()
    return snap


def mk_history(db_session, listing: Listing, price: str = "1000.00", days: int = 20, n: int = 12):
    """`n` snapshots espaçados em `days` dias, todos a `price`, antes de NOW."""
    step = timedelta(days=days) / (n - 1)
    for i in range(n):
        mk_snapshot(
            db_session,
            listing,
            price,
            at=NOW - timedelta(days=days) + step * i - timedelta(hours=1),
        )
