"""Deal Score (etapa 2 do design §8): componentes normalizados 0..1 e total 0..100.

Aritmética só com `Decimal`; cada componente é quantizado a 4 casas e o total é o
piso (`floor`) da soma ponderada — arredondar para baixo nunca empurra um deal para
dentro de um limiar. `p` = preço final comparável (`COALESCE(final_price, price)`).

O "De/Por" (`list_price`) do marketplace é só um sinal fraco: contribui no máximo
`list_price_cap` do componente de desconto, e só quando supera o desconto real
calculado sobre o histórico.
"""

from collections.abc import Mapping
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal

from app.curation.config import COMPONENTS, CategoryRules, ScoringConfig
from app.curation.facts import SnapshotFacts

ZERO = Decimal("0")
ONE = Decimal("1")
FOUR_PLACES = Decimal("0.0001")
RATING_MAX = Decimal("5")


def clamp01(value: Decimal) -> Decimal:
    return max(ZERO, min(ONE, value))


def q4(value: Decimal) -> Decimal:
    return clamp01(value).quantize(FOUR_PLACES, rounding=ROUND_HALF_UP)


def discount_vs_median(facts: SnapshotFacts, cfg: ScoringConfig) -> Decimal:
    params = cfg.components.discount_vs_median
    p = facts.comparable_price
    medians = [m for m in (facts.history.median_30d, facts.history.median_90d) if m]
    median_part = ZERO
    if medians:
        ref = min(medians)  # conservador: preço inflado antes da "promoção" pesa menos
        median_part = clamp01((ref - p) / ref / params.full_discount)
    list_part = ZERO
    if facts.list_price and facts.list_price > facts.item_price:
        off = (facts.list_price - facts.item_price) / facts.list_price
        list_part = params.list_price_cap * clamp01(off / params.full_discount)
    return max(median_part, list_part)


def historical_low(facts: SnapshotFacts, cfg: ScoringConfig) -> Decimal:
    minimum = facts.history.min_price
    if not minimum:
        return ZERO
    p = facts.comparable_price
    if p <= minimum:
        return ONE
    return clamp01(ONE - ((p - minimum) / minimum) / cfg.components.historical_low.decay)


def cross_listing(facts: SnapshotFacts, cfg: ScoringConfig) -> Decimal:
    peers = facts.peer_prices
    if facts.product_id is None or not peers:
        return cfg.components.cross_listing.neutral
    p = facts.comparable_price
    higher = sum(1 for x in peers if x > p)
    equal = sum(1 for x in peers if x == p)
    return (Decimal(higher) + Decimal(equal) / 2) / len(peers)


def seller(facts: SnapshotFacts, cfg: ScoringConfig) -> Decimal:
    params = cfg.components.seller
    if not facts.seller_known:
        return params.unknown
    if facts.seller_official:
        return params.official
    if facts.seller_reputation is not None:
        return clamp01(facts.seller_reputation / 100)
    return params.default


def rating(facts: SnapshotFacts, rules: CategoryRules, cfg: ScoringConfig) -> Decimal:
    """Média Bayesiana `(C·m + n·r)/(C + n)` normalizada de [floor, 5] para [0, 1]."""
    params = cfg.components.rating
    votes = 0
    if facts.rating is not None:
        if facts.rating_count is not None:
            votes = facts.rating_count
        elif facts.sold_count:
            votes = int(
                (Decimal(facts.sold_count) * params.sold_count_vote_ratio).to_integral_value(
                    rounding=ROUND_FLOOR
                )
            )
    prior_votes = Decimal(params.prior_votes)
    observed = facts.rating if facts.rating is not None else ZERO
    bayes = (prior_votes * rules.rating_prior_mean + votes * observed) / (prior_votes + votes)
    return clamp01((bayes - params.floor) / (RATING_MAX - params.floor))


def shipping(facts: SnapshotFacts, cfg: ScoringConfig) -> Decimal:
    params = cfg.components.shipping
    if facts.shipping_cost is None:
        return params.unknown
    if facts.shipping_cost == 0:
        return ONE
    share = facts.shipping_cost / facts.comparable_price
    return clamp01(ONE - share / params.max_share)


def score_components(
    facts: SnapshotFacts, rules: CategoryRules, cfg: ScoringConfig
) -> dict[str, Decimal]:
    raw = {
        "discount_vs_median": discount_vs_median(facts, cfg),
        "historical_low": historical_low(facts, cfg),
        "cross_listing": cross_listing(facts, cfg),
        "seller": seller(facts, cfg),
        "rating": rating(facts, rules, cfg),
        "category_relevance": rules.relevance,
        "shipping": shipping(facts, cfg),
    }
    return {name: q4(raw[name]) for name in COMPONENTS}


def total_score(components: Mapping[str, Decimal], weights: Mapping[str, int]) -> int:
    weighted = sum((components[name] * weights[name] for name in COMPONENTS), ZERO)
    return max(0, min(100, int(weighted.to_integral_value(rounding=ROUND_FLOOR))))
