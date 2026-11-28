"""Fábricas de fatos/estatísticas para testes puros da curadoria."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from app.curation.config import load_scoring_config
from app.curation.facts import SnapshotFacts
from app.pricing.stats import PriceStats

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
CFG = load_scoring_config()


def make_stats(**overrides: Any) -> PriceStats:
    """Histórico vazio por padrão (nenhum snapshot anterior)."""
    base = PriceStats(
        listing_id=1,
        snapshot_count=0,
        history_days=0,
        first_observed_at=None,
        last_observed_at=None,
        min_price=None,
        median_30d=None,
        median_90d=None,
    )
    return replace(base, **overrides)


def rich_stats(**overrides: Any) -> PriceStats:
    """20 dias, 12 snapshots, mediana e mínimo 1000.00."""
    values: dict[str, Any] = {
        "snapshot_count": 12,
        "history_days": 20,
        "first_observed_at": NOW - timedelta(days=20),
        "last_observed_at": NOW - timedelta(days=1),
        "min_price": Decimal("1000.00"),
        "median_30d": Decimal("1000.00"),
        "median_90d": Decimal("1000.00"),
    }
    values.update(overrides)
    return make_stats(**values)


def make_facts(**overrides: Any) -> SnapshotFacts:
    """Item "limpo": passa em todos os gates (doméstico, frete conhecido, vendedor oficial)."""
    base = SnapshotFacts(
        snapshot_id=1,
        listing_id=1,
        marketplace="shopee",
        title="Placa de Vídeo RTX 4070 Super 12GB",
        category_slug="placas-de-video",
        category_active=True,
        data_origin="real",
        source="api",
        observed_at=NOW,
        available=True,
        price=Decimal("1000.00"),
        price_with_coupon=None,
        list_price=None,
        shipping_cost=Decimal("0.00"),
        international=False,
        comparable_price=Decimal("1000.00"),
        rating=Decimal("4.80"),
        rating_count=500,
        sold_count=None,
        seller_known=True,
        seller_official=True,
        seller_reputation=None,
        coupon_still_valid=None,
        product_id=None,
        peer_prices=(),
        history=make_stats(),
    )
    return replace(base, **overrides)


def rules(slug: str | None = "placas-de-video", **category_config: Any):
    config = {"min_sane_price": "400.00", "accessory_blocklist": ["suporte", "cabo"]}
    config.update(category_config)
    return CFG.for_category(slug, config)
