"""Registro de conectores por feature flag.

- Mocks entram se `MOCK_CONNECTORS=true` e `APP_ENV != production`.
- Conector real substitui o mock do mesmo marketplace quando `<MKT>_ENABLED=true`.
- Em `production` nenhum conector mock é registrado, em hipótese alguma.
"""

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, NoReturn

from redis import Redis

from app.connectors.base import (
    AffiliateLinkResult,
    Capability,
    MarketplaceConnector,
    RawListing,
    SubIds,
    UnsupportedCapability,
)
from app.connectors.http import ResilientClient
from app.connectors.mock import AliExpressMock, AmazonMock, MercadoLivreMock, ShopeeMock
from app.connectors.real.aliexpress import ALIEXPRESS_BASE_URL, AliExpressConnector
from app.connectors.real.shopee import SHOPEE_BASE_URL, ShopeeConnector
from app.core.config import MARKETPLACE_CODES, MarketplaceCode, Settings
from app.core.redis import CHECK_TIMEOUT_S
from app.discovery.errors import connector_error_hook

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
    """Conector sem capacidades, usado como stub em testes de orquestração."""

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


def _real_connector(settings: Settings, code: MarketplaceCode) -> MarketplaceConnector:
    if code not in ("shopee", "aliexpress"):
        raise ValueError(f"{code}: conector real fora do MVP")
    redis = Redis.from_url(
        str(settings.redis_url),
        socket_timeout=CHECK_TIMEOUT_S,
        socket_connect_timeout=CHECK_TIMEOUT_S,
    )
    if code == "shopee":
        if not settings.shopee_app_id or not settings.shopee_app_secret:
            raise ValueError("Shopee exige App ID e App Secret")
        client = ResilientClient(
            code, redis=redis, base_url=SHOPEE_BASE_URL, on_error=connector_error_hook
        )
        return ShopeeConnector(
            client, settings.shopee_app_id, settings.shopee_app_secret.get_secret_value()
        )
    if not (
        settings.aliexpress_app_key
        and settings.aliexpress_app_secret
        and settings.aliexpress_tracking_id
    ):
        raise ValueError("AliExpress exige App Key, App Secret e Tracking ID")
    client = ResilientClient(
        code, redis=redis, base_url=ALIEXPRESS_BASE_URL, on_error=connector_error_hook
    )
    return AliExpressConnector(
        client,
        settings.aliexpress_app_key,
        settings.aliexpress_app_secret.get_secret_value(),
        settings.aliexpress_tracking_id,
    )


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
            registry[code] = _checked(code, _real_connector(settings, code), expected_origin="real")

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
