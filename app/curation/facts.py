"""Fatos de um snapshot, já lidos do banco: entrada das funções puras da curadoria."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from app.pricing.stats import PriceStats


@dataclass(frozen=True)
class SnapshotFacts:
    snapshot_id: int
    listing_id: int
    marketplace: str
    title: str
    category_slug: str | None
    category_active: bool
    data_origin: str  # real | mock
    source: str  # api | manual | mock
    observed_at: datetime
    available: bool
    price: Decimal
    price_with_coupon: Decimal | None
    list_price: Decimal | None
    shipping_cost: Decimal | None  # None = frete desconhecido
    international: bool  # snapshot com impostos de importação estimados
    comparable_price: Decimal  # COALESCE(final_price, price)
    rating: Decimal | None
    rating_count: int | None
    sold_count: int | None
    seller_known: bool
    seller_official: bool
    seller_reputation: Decimal | None  # 0..100
    coupon_still_valid: bool | None  # None = nenhum cupom aplicado no snapshot
    product_id: int | None
    peer_prices: tuple[Decimal, ...]  # preços comparáveis de outros listings do produto
    history: PriceStats  # histórico ANTERIOR ao snapshot (until=observed_at)

    @property
    def item_price(self) -> Decimal:
        """Preço do item (com cupom, se houver), sem frete nem impostos."""
        return self.price_with_coupon if self.price_with_coupon is not None else self.price
