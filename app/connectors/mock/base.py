"""Base dos conectores mock: lê fixtures no formato nativo e usa o parser real."""

import json
from collections.abc import Callable, Iterable
from decimal import Decimal
from functools import cached_property
from pathlib import Path
from typing import Any, ClassVar, Literal
from urllib.parse import quote, urlparse

import structlog
from pydantic import ValidationError

from app.catalog.seed import CategorySpec
from app.connectors.base import (
    AffiliateLinkResult,
    Capability,
    DataOrigin,
    RawListing,
    SubIds,
    UnsupportedCapability,
    require,
)
from app.connectors.money import parse_money, parse_rating
from app.core.config import MarketplaceCode

FIXTURES_ROOT = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "marketplaces"
MOCK_LINK_HOST = "mock.zapofertas.invalid"  # TLD .invalid (RFC 2606): nunca resolve

log = structlog.get_logger(__name__)

Parser = Callable[..., list[RawListing]]


def load_fixture(path: Path) -> dict[str, Any]:
    """Carrega JSON com números decimais como `Decimal` (nunca `float`)."""
    return json.loads(Path(path).read_text(encoding="utf-8"), parse_float=Decimal)


def dig(node: Any, *path: str | int) -> Any:
    """Acesso aninhado tolerante: devolve `None` se qualquer passo faltar."""
    for key in path:
        if isinstance(node, dict):
            node = node.get(key)
        elif isinstance(node, list) and isinstance(key, int) and -len(node) <= key < len(node):
            node = node[key]
        else:
            return None
        if node is None:
            return None
    return node


def to_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def to_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(str(value).strip())
    except ValueError:
        return None


def build_listings(
    marketplace: MarketplaceCode,
    raw_items: Iterable[Any],
    to_fields: Callable[[dict[str, Any]], dict[str, Any] | None],
    data_origin: DataOrigin,
) -> list[RawListing]:
    """Converte itens brutos em `RawListing`, descartando (com log) os malformados."""
    listings: list[RawListing] = []
    for item in raw_items or []:
        if not isinstance(item, dict):
            continue
        try:
            fields = to_fields(item)
            if fields is None:
                log.warning("listing_skipped", marketplace=marketplace, reason="sem preço válido")
                continue
            listings.append(
                RawListing(marketplace=marketplace, data_origin=data_origin, raw=item, **fields)
            )
        except (ValidationError, KeyError, TypeError, ValueError) as exc:
            log.warning("listing_skipped", marketplace=marketplace, reason=type(exc).__name__)
    return listings


def positive_or_none(value: Any, *, unit: Literal["unit", "cents", "micros"] = "unit"):
    """Preço > 0 ou `None`. As APIs alvo usam formato US (`.` decimal)."""
    amount = parse_money(value, unit=unit, decimal_sep=".")
    return amount if amount is not None and amount > 0 else None


def rating_or_none(value: Any, *, scale_max: Decimal = Decimal("5")) -> Decimal | None:
    """Avaliação em 0..scale_max; 0 é tratado como "sem avaliação" (`None`)."""
    rating = parse_rating(value, scale_max=scale_max)
    return rating if rating else None


class MockConnector:
    """Conector mock genérico. Subclasses definem marketplace, capacidades, parser e pasta."""

    marketplace: ClassVar[MarketplaceCode]
    capabilities: ClassVar[frozenset[Capability]]
    data_origin: ClassVar[DataOrigin] = "mock"
    FIXTURE_DIR: ClassVar[Path]
    parser: ClassVar[Parser]

    @cached_property
    def _catalog(self) -> dict[str, list[RawListing]]:
        catalog: dict[str, list[RawListing]] = {}
        for path in sorted(self.FIXTURE_DIR.glob("discover_*.json")):
            slug = path.stem.removeprefix("discover_")
            items = type(self).parser(load_fixture(path), data_origin=self.data_origin)
            catalog[slug] = [i.model_copy(update={"category_hint": slug}) for i in items]
        return catalog

    def discover(self, category: CategorySpec, limit: int) -> list[RawListing]:
        if not self.capabilities & {Capability.DISCOVER_DEALS, Capability.SEARCH}:
            raise UnsupportedCapability(f"{self.marketplace}: discover/search não declarados")
        return list(self._catalog.get(category.slug, []))[: max(limit, 0)]

    def get_item(self, external_id: str) -> RawListing | None:
        require(self, Capability.GET_ITEM)
        for items in self._catalog.values():
            for item in items:
                if item.external_id == external_id:
                    return item
        return None

    def make_affiliate_link(self, canonical_url: str, sub_ids: SubIds) -> AffiliateLinkResult:
        require(self, Capability.AFFILIATE_LINK)
        external_id = self._external_id_for(canonical_url)
        subs = sub_ids.as_list()
        url = (
            f"https://{MOCK_LINK_HOST}/{self.marketplace}/{quote(external_id, safe='')}"
            f"?sub={quote('-'.join(subs), safe='-')}"
        )
        return AffiliateLinkResult(
            url=url, short_url=None, tracking_id=None, sub_ids=subs, generated_by="mock"
        )

    def _external_id_for(self, canonical_url: str) -> str:
        for items in self._catalog.values():
            for item in items:
                if str(item.canonical_url) == canonical_url:
                    return item.external_id
        segments = [s for s in urlparse(canonical_url).path.split("/") if s]
        return segments[-1] if segments else "unknown"
