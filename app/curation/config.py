"""Configuração da curadoria (`config/scoring.yaml`), validada com Pydantic.

Erros de config levantam `ScoringConfigError` — o worker e os CLIs carregam o arquivo na
subida, então config inválida impede o processo de subir.
"""

import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated, Any, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from app.core.config import DEFAULT_SCORING_PATH

__all__ = [
    "COMPONENTS",
    "DEFAULT_SCORING_PATH",
    "CategoryOverride",
    "CategoryRules",
    "ScoringConfig",
    "ScoringConfigError",
    "load_scoring_config",
    "normalize_text",
]

COMPONENTS: tuple[str, ...] = (
    "discount_vs_median",
    "historical_low",
    "cross_listing",
    "seller",
    "rating",
    "category_relevance",
    "shipping",
)
CONFIDENCE_COMPONENTS: tuple[str, ...] = (
    "history_days",
    "snapshots",
    "freshness",
    "completeness",
    "product_match",
)

UnitDecimal = Annotated[Decimal, Field(ge=0, le=1)]


class ScoringConfigError(ValueError):
    """Config de scoring inválida (arquivo, validação ou override de categoria)."""


def normalize_text(text: str) -> str:
    """Casefold sem acentos (comparação de títulos e termos de acessório)."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold().strip()


def _reject_floats(value: Any) -> Any:
    if isinstance(value, float):
        raise ValueError('float não é aceito; escreva o decimal entre aspas (ex.: "0.70")')
    if isinstance(value, dict):
        for item in value.values():
            _reject_floats(item)
    if isinstance(value, list):
        for item in value:
            _reject_floats(item)
    return value


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    @model_validator(mode="before")
    @classmethod
    def _no_float(cls, data: Any) -> Any:
        return _reject_floats(data)


def _check_weights(weights: Mapping[str, int]) -> dict[str, int]:
    unknown = set(weights) - set(COMPONENTS)
    missing = [c for c in COMPONENTS if c not in weights]
    if unknown:
        raise ValueError(f"componentes desconhecidos em weights: {sorted(unknown)}")
    if missing:
        raise ValueError(f"faltam pesos para: {missing}")
    if any(w < 0 for w in weights.values()):
        raise ValueError("pesos devem ser >= 0")
    total = sum(weights.values())
    if total != 100:
        raise ValueError(f"soma dos pesos deve ser 100 (atual: {total})")
    return {c: weights[c] for c in COMPONENTS}


class Thresholds(_Model):
    auto_min_score: int = Field(default=80, ge=0, le=100)
    auto_min_confidence: Decimal = Field(default=Decimal("0.70"), ge=0, le=1)
    review_min_score: int = Field(default=60, ge=0, le=100)
    auto_min_history_snapshots: int = Field(default=3, ge=1)
    auto_min_history_days: int = Field(default=7, ge=0)

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.review_min_score > self.auto_min_score:
            raise ValueError("review_min_score deve ser <= auto_min_score")
        return self


class GateParams(_Model):
    max_price_age_minutes: int = Field(ge=1)
    min_seller_reputation: Decimal = Field(ge=0, le=100)
    default_min_sane_price: Decimal = Field(gt=0)
    accessory_blocklist: list[str] = Field(default_factory=list)


class ApprovalBlockerParams(_Model):
    # Desconto acima disto sobre a referência própria (menor mediana 30/90d) = suspeito.
    max_auto_discount_pct: UnitDecimal
    # Com pares: preço abaixo de `min_peer_ratio × mediana dos pares` = suspeito.
    min_peer_ratio: UnitDecimal


class DiscountParams(_Model):
    full_discount: Decimal = Field(gt=0, le=1)
    list_price_cap: UnitDecimal


class HistoricalLowParams(_Model):
    decay: Decimal = Field(gt=0)


class CrossListingParams(_Model):
    max_age_hours: int = Field(ge=1)
    neutral: UnitDecimal


class SellerParams(_Model):
    official: UnitDecimal
    unknown: UnitDecimal
    default: UnitDecimal


class RatingParams(_Model):
    prior_mean: Decimal = Field(ge=0, le=5)
    prior_votes: int = Field(ge=1)
    floor: Decimal = Field(ge=0, lt=5)
    sold_count_vote_ratio: Decimal = Field(ge=0)


class RelevanceParams(_Model):
    default: UnitDecimal


class ShippingParams(_Model):
    unknown: UnitDecimal
    max_share: Decimal = Field(gt=0)


class ComponentParams(_Model):
    discount_vs_median: DiscountParams
    historical_low: HistoricalLowParams
    cross_listing: CrossListingParams
    seller: SellerParams
    rating: RatingParams
    category_relevance: RelevanceParams
    shipping: ShippingParams


class CompletenessWeights(_Model):
    shipping: UnitDecimal
    seller: UnitDecimal
    rating: UnitDecimal

    @model_validator(mode="after")
    def _sum_one(self) -> Self:
        if self.shipping + self.seller + self.rating != 1:
            raise ValueError("confidence.completeness deve somar 1")
        return self


class ProductMatchParams(_Model):
    no_product: UnitDecimal
    product_alone: UnitDecimal
    with_peers: UnitDecimal


class SourceFactors(_Model):
    api: UnitDecimal
    manual: UnitDecimal
    mock: UnitDecimal


class ConfidenceParams(_Model):
    weights: dict[str, Decimal]
    target_history_days: int = Field(ge=1)
    target_snapshots: int = Field(ge=1)
    completeness: CompletenessWeights
    product_match: ProductMatchParams
    source_factor: SourceFactors

    @field_validator("weights")
    @classmethod
    def _weights(cls, value: dict[str, Decimal]) -> dict[str, Decimal]:
        if set(value) != set(CONFIDENCE_COMPONENTS):
            expected = list(CONFIDENCE_COMPONENTS)
            raise ValueError(f"confidence.weights deve ter exatamente {expected}")
        if any(not 0 <= w <= 1 for w in value.values()) or sum(value.values()) != 1:
            raise ValueError("confidence.weights: cada peso em 0..1 e soma 1")
        return {c: value[c] for c in CONFIDENCE_COMPONENTS}


class CategoryOverride(_Model):
    relevance: Decimal | None = Field(default=None, ge=0, le=1)
    max_auto_discount_pct: Decimal | None = Field(default=None, ge=0, le=1)
    rating_prior_mean: Decimal | None = Field(default=None, ge=0, le=5)
    weights: dict[str, int] | None = None


@dataclass(frozen=True)
class CategoryRules:
    """Parâmetros efetivos de uma categoria (defaults + overrides já mesclados)."""

    slug: str | None
    weights: dict[str, int]
    relevance: Decimal
    rating_prior_mean: Decimal
    min_sane_price: Decimal
    accessory_terms: tuple[str, ...]
    max_auto_discount_pct: Decimal
    has_sane_price: bool = True  # False: a categoria não define piso (usa o default)


class ScoringConfig(_Model):
    version: str = Field(min_length=1, max_length=32)
    thresholds: Thresholds
    gates: GateParams
    approval_blockers: ApprovalBlockerParams
    weights: dict[str, int]
    components: ComponentParams
    confidence: ConfidenceParams
    categories: dict[str, CategoryOverride] = Field(default_factory=dict)

    @field_validator("version", mode="before")
    @classmethod
    def _version_str(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @field_validator("weights")
    @classmethod
    def _weights(cls, value: dict[str, int]) -> dict[str, int]:
        return _check_weights(value)

    @model_validator(mode="after")
    def _category_weights(self) -> Self:
        for slug, override in self.categories.items():
            if override.weights is not None:
                try:
                    _check_weights({**self.weights, **override.weights})
                except ValueError as exc:
                    raise ValueError(f"categories.{slug}.weights: {exc}") from exc
        return self

    def for_category(
        self, slug: str | None, category_config: Mapping[str, Any] | None
    ) -> CategoryRules:
        """Mescla defaults, `categories[slug]` do YAML e `category.config` do banco."""
        cat_cfg = dict(category_config or {})
        try:
            db_override = CategoryOverride.model_validate(cat_cfg.get("scoring") or {})
        except ValidationError as exc:
            raise ScoringConfigError(f"category.config.scoring de {slug!r}: {exc}") from exc
        file_override = self.categories.get(slug or "", CategoryOverride())

        weights = dict(self.weights)
        relevance = self.components.category_relevance.default
        prior = self.components.rating.prior_mean
        max_discount = self.approval_blockers.max_auto_discount_pct
        for override in (file_override, db_override):
            if override.max_auto_discount_pct is not None:
                max_discount = override.max_auto_discount_pct
            if override.weights:
                weights.update(override.weights)
            if override.relevance is not None:
                relevance = override.relevance
            if override.rating_prior_mean is not None:
                prior = override.rating_prior_mean
        try:
            weights = _check_weights(weights)
        except ValueError as exc:
            raise ScoringConfigError(f"pesos da categoria {slug!r}: {exc}") from exc

        min_sane = _parse_sane_price(slug, cat_cfg.get("min_sane_price"))
        category_terms = cat_cfg.get("accessory_blocklist")
        if category_terms is None:
            category_terms = []
        if not isinstance(category_terms, list) or not all(
            isinstance(t, str) for t in category_terms
        ):
            raise ScoringConfigError(f"accessory_blocklist de {slug!r} deve ser lista de strings")

        terms: list[str] = []
        if not cat_cfg.get("accessory_ignore_global"):
            terms.extend(self.gates.accessory_blocklist)
        terms.extend(category_terms)
        normalized = tuple(dict.fromkeys(t for t in map(normalize_text, terms) if t))

        return CategoryRules(
            slug=slug,
            weights=weights,
            relevance=relevance,
            rating_prior_mean=prior,
            min_sane_price=min_sane if min_sane is not None else self.gates.default_min_sane_price,
            accessory_terms=normalized,
            max_auto_discount_pct=max_discount,
            has_sane_price=min_sane is not None,
        )


def _parse_sane_price(slug: str | None, raw: Any) -> Decimal | None:
    if raw is None:
        return None
    if isinstance(raw, float):
        raise ScoringConfigError(f"min_sane_price de {slug!r} é float; use string")
    try:
        value = Decimal(str(raw))
    except InvalidOperation as exc:
        raise ScoringConfigError(f"min_sane_price de {slug!r} inválido: {raw!r}") from exc
    if not value > 0:
        raise ScoringConfigError(f"min_sane_price de {slug!r} deve ser > 0: {raw!r}")
    return value


def load_scoring_config(path: Path | str | None = None) -> ScoringConfig:
    path = Path(path) if path is not None else DEFAULT_SCORING_PATH
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ScoringConfigError(f"config de scoring não encontrado: {path}") from exc
    except yaml.YAMLError as exc:
        raise ScoringConfigError(f"YAML inválido em {path}: {exc}") from exc
    try:
        return ScoringConfig.model_validate(data or {})
    except ValidationError as exc:
        raise ScoringConfigError(f"config de scoring inválido ({path}): {exc}") from exc
