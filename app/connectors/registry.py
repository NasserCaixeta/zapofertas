"""Registro de conectores por feature flag.

- Mocks entram se `MOCK_CONNECTORS=true` e `APP_ENV != production`.
- Conector real substitui o mock do mesmo marketplace quando `<MKT>_ENABLED=true`.
- Em `production` nenhum conector mock é registrado, em hipótese alguma.
"""

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, NoReturn

from app.connectors.base import (
    AffiliateLinkResult,
    Capability,
    MarketplaceConnector,
    RawListing,
    SubIds,
    UnsupportedCapability,
)
from app.connectors.mock import AliExpressMock, AmazonMock, MercadoLivreMock, ShopeeMock
from app.core.config import MARKETPLACE_CODES, MarketplaceCode, Settings

if TYPE_CHECKING:
    from app.catalog.seed import CategorySpec

ConnectorFactory = Callable[[], MarketplaceConnector]

MOCK_FACTORIES: dict[MarketplaceCode, ConnectorFactory] = {
    "shopee": ShopeeMock,
    "aliexpress": AliExpressMock,
    "amazon": AmazonMock,
    "mercadolivre": MercadoLivreMock,
}


class NotImplementedConnector:
    """Placeholder do conector real (trocado na fase 7). Não declara capacidades."""

    data_origin = "real"
    capabilities: frozenset[Capability] = frozenset()

    def __init__(self, marketplace: MarketplaceCode) -> None:
        self.marketplace = marketplace

    def _unsupported(self, op: str) -> NoReturn:
        raise UnsupportedCapability(
            f"{self.marketplace}: conector real ainda não implementado ({op})"
        )

    def discover(self, category: "CategorySpec", limit: int) -> list[RawListing]:
        self._unsupported("discover")

    def get_item(self, external_id: str) -> RawListing | None:
        self._unsupported("get_item")

    def make_affiliate_link(self, canonical_url: str, sub_ids: SubIds) -> AffiliateLinkResult:
        self._unsupported("make_affiliate_link")


def _real_factory(code: MarketplaceCode) -> ConnectorFactory:
    return lambda: NotImplementedConnector(code)


def build_registry(
    settings: Settings,
    mock_factories: Mapping[MarketplaceCode, ConnectorFactory] | None = None,
) -> dict[MarketplaceCode, MarketplaceConnector]:
    factories = MOCK_FACTORIES if mock_factories is None else mock_factories
    is_production = settings.app_env == "production"
    registry: dict[MarketplaceCode, MarketplaceConnector] = {}

    if settings.mock_connectors and not is_production:
        for code, factory in factories.items():
            registry[code] = _checked(code, factory(), expected_origin="mock")

    for code in MARKETPLACE_CODES:
        if getattr(settings, f"{code}_enabled", False):
            registry[code] = _checked(code, _real_factory(code)(), expected_origin="real")

    if is_production and any(c.data_origin == "mock" for c in registry.values()):
        raise RuntimeError("conector mock registrado em production")  # defesa em profundidade
    return registry


def _checked(
    code: MarketplaceCode, connector: MarketplaceConnector, *, expected_origin: str
) -> MarketplaceConnector:
    if connector.marketplace != code:
        raise ValueError(
            f"factory registrada para {code!r} devolveu conector de {connector.marketplace!r}"
        )
    if connector.data_origin != expected_origin:
        raise ValueError(f"{code}: esperado data_origin={expected_origin!r}")
    return connector
