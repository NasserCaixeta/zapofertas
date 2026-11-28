"""Helpers de banco para os testes da publicação (fase 5)."""

from datetime import datetime
from decimal import Decimal
from itertools import count

from sqlalchemy import select

from app.catalog.models import Category, Listing, Marketplace, Product
from app.curation.models import Deal, DealScore
from app.publishing.models import Channel
from tests.db.curation_helpers import NOW, mk_listing, mk_snapshot

__all__ = ["NOW", "mk_channel", "mk_deal", "mk_product", "new_snapshot"]

_seq = count(1)


def mk_channel(
    db_session,
    type: str = "dry_run",
    external_id: str | None = None,
    *,
    authorized: bool = True,
    paused: bool = False,
    daily_limit: int = 100,
    min_interval_s: int = 0,
    active_hours: dict | None = None,
) -> Channel:
    channel = Channel(
        type=type,
        name=f"{type} teste",
        external_id=external_id or f"{type}-{next(_seq)}",
        authorized=authorized,
        paused=paused,
        daily_limit=daily_limit,
        min_interval_s=min_interval_s,
        active_hours=active_hours if active_hours is not None else {},
    )
    db_session.add(channel)
    db_session.flush()
    return channel


def _category(db_session) -> Category:
    category = db_session.scalar(select(Category).where(Category.slug == "placas-de-video"))
    if category is None:
        category = Category(
            slug="placas-de-video",
            name="Placas de vídeo",
            config={"min_sane_price": "400.00", "accessory_blocklist": []},
        )
        db_session.add(category)
        db_session.flush()
    return category


def mk_product(db_session, name: str = "RTX 4070") -> Product:
    product = Product(canonical_name=name)
    db_session.add(product)
    db_session.flush()
    return product


def new_snapshot(
    db_session,
    listing: Listing,
    price: str = "700.00",
    *,
    at: datetime | None = None,
    coupon_code: str | None = None,
    coupon_price: str | None = None,
    available: bool = True,
    shipping: str | None = "0.00",
    taxes: str | None = None,
):
    snap = mk_snapshot(
        db_session,
        listing,
        price,
        at=at or NOW,
        coupon_price=coupon_price,
        available=available,
        shipping=shipping,
        taxes=taxes,
    )
    if coupon_code:
        snap.coupon_code = coupon_code
        db_session.flush()
    return snap


def mk_deal(
    db_session,
    marketplace: Marketplace,
    *,
    origin: str = "real",
    status: str = "approved",
    price: str = "700.00",
    at: datetime | None = None,
    listing: Listing | None = None,
    product: Product | None = None,
    coupon_code: str | None = None,
    coupon_price: str | None = None,
    available: bool = True,
    shipping: str | None = "0.00",
    taxes: str | None = None,
    median_30d: str | None = "1000.00",
    median_90d: str | None = "1100.00",
    title: str = "Placa de Vídeo RTX 4070 Super",
    score: int = 85,
) -> Deal:
    if listing is None:
        listing = mk_listing(
            db_session,
            marketplace,
            _category(db_session),
            f"L{next(_seq)}",
            title=title,
            product=product,
            data_origin=origin,
        )
        listing.image_url = f"https://cf.shopee.com.br/file/{listing.external_id}.jpg"
        db_session.flush()
    snap = new_snapshot(
        db_session,
        listing,
        price,
        at=at,
        coupon_code=coupon_code,
        coupon_price=coupon_price,
        available=available,
        shipping=shipping,
        taxes=taxes,
    )
    deal = Deal(
        snapshot_id=snap.id,
        listing_id=listing.id,
        status=status,
        score=score,
        confidence=Decimal("0.90"),
        scoring_version="teste",
        data_origin=origin,
        evaluated_at=at or NOW,
    )
    db_session.add(deal)
    db_session.flush()
    db_session.add(
        DealScore(
            deal_id=deal.id,
            components={"inputs": {"median_30d": median_30d, "median_90d": median_90d}},
            weights={},
            total=score,
        )
    )
    db_session.flush()
    return deal


class FakeShopee:
    """Conector "real" de teste: link https://s.shopee.com.br (host da allowlist)."""

    marketplace = "shopee"
    data_origin = "real"

    def __init__(self, *, url: str | None = None, fail: bool = False) -> None:
        from app.connectors.base import Capability

        self.capabilities = frozenset({Capability.GET_ITEM, Capability.AFFILIATE_LINK})
        self.url, self.fail, self.calls = url, fail, 0

    def discover(self, category, limit):  # pragma: no cover - não usado
        return []

    def get_item(self, external_id):  # pragma: no cover - não usado
        return None

    def make_affiliate_link(self, canonical_url, sub_ids):
        from app.connectors.base import AffiliateLinkResult

        self.calls += 1
        if self.fail:
            raise RuntimeError("api fora")
        subs = sub_ids.as_list()
        return AffiliateLinkResult(
            url=self.url or f"https://s.shopee.com.br/aff?sub={'-'.join(subs)}",
            short_url=None,
            tracking_id="trk-1",
            sub_ids=subs,
            generated_by="api",
        )
