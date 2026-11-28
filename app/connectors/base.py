"""Contrato de conectores de marketplace (síncrono; ver plano §Architecture)."""

from decimal import Decimal
from enum import StrEnum, auto
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

from app.core.config import MarketplaceCode

if TYPE_CHECKING:
    from app.catalog.seed import CategorySpec

DataOrigin = Literal["real", "mock"]
# Condições de um desconto que não entram no preço comparável (design §8): viram flags na
# mensagem. `app_only` só no app; `pix` só no Pix; `new_users` só novos usuários;
# `members` só assinantes/membros.
Condition = Literal["app_only", "pix", "new_users", "members"]


class Capability(StrEnum):
    DISCOVER_DEALS = auto()
    SEARCH = auto()
    GET_ITEM = auto()
    PRICE = auto()
    AVAILABILITY = auto()
    COUPONS = auto()
    AFFILIATE_LINK = auto()


class RawListing(BaseModel):
    """Anúncio como veio do marketplace, já com tipos normalizados (Decimal, URLs)."""

    model_config = ConfigDict(frozen=True)

    marketplace: MarketplaceCode
    external_id: str
    canonical_url: HttpUrl
    title: str
    image_url: HttpUrl | None
    price: Decimal = Field(gt=0)
    list_price: Decimal | None
    currency: str = "BRL"
    available: bool
    seller_external_id: str | None
    seller_name: str | None
    seller_is_official: bool | None
    rating: Decimal | None
    rating_count: int | None
    sold_count: int | None
    coupon_code: str | None
    # Frete até o CEP de referência, quando o marketplace informa (None = desconhecido).
    shipping_cost: Decimal | None = Field(default=None, ge=0)
    # Compra internacional (incide II/ICMS estimados no preço final).
    international: bool = False
    identifiers: dict[str, str] = Field(default_factory=dict)
    conditions: tuple[Condition, ...] = ()
    category_hint: str | None
    data_origin: DataOrigin
    raw: dict[str, Any]

    @field_validator("price", "list_price", "rating", "shipping_cost", mode="before")
    @classmethod
    def _no_float(cls, value: Any) -> Any:
        if isinstance(value, float):
            raise ValueError("float não é aceito para valores decimais; use parse_money/Decimal")
        return value


class SubIds(BaseModel):
    channel: str
    campaign: str | None = None
    deal_id: int | None = None

    def as_list(self) -> list[str]:
        """Ordem fixa (channel, campaign, deal_id), sem `None`."""
        return [str(v) for v in (self.channel, self.campaign, self.deal_id) if v is not None]


class AffiliateLinkResult(BaseModel):
    url: HttpUrl
    short_url: HttpUrl | None
    tracking_id: str | None
    sub_ids: list[str]
    generated_by: Literal["api", "manual", "mock"]


@runtime_checkable
class MarketplaceConnector(Protocol):
    marketplace: MarketplaceCode
    capabilities: frozenset[Capability]
    data_origin: DataOrigin

    def discover(self, category: "CategorySpec", limit: int) -> list[RawListing]: ...

    def get_item(self, external_id: str) -> RawListing | None: ...

    def make_affiliate_link(self, canonical_url: str, sub_ids: SubIds) -> AffiliateLinkResult: ...


class UnsupportedCapability(Exception):
    """Chamada a uma capacidade que o conector não declarou (erro de programação)."""


def require(connector: MarketplaceConnector, cap: Capability) -> None:
    if cap not in connector.capabilities:
        raise UnsupportedCapability(
            f"{connector.marketplace}: capacidade {cap.value!r} não declarada"
        )
