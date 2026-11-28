"""Confiança 0..1 do deal, separada do score (design §8).

`total = floor₂(Σ wᵢ·cᵢ × fator_da_fonte)`, pesos em config/scoring.yaml. Componentes
(histórico ANTERIOR ao snapshot):

- `history_days`: `min(dias de histórico / target_history_days, 1)`;
- `snapshots`: `min(nº de snapshots / target_snapshots, 1)`;
- `freshness`: `1 − idade/max_price_age` (o gate `stale_price` cobre o resto);
- `completeness`: frete, vendedor e rating conhecidos (pesos configuráveis) — é aqui que
  frete doméstico desconhecido reduz a confiança;
- `product_match`: sem produto, produto sem outros listings, produto com outros listings.

Fator da fonte: `api > manual > mock`; em `local`/`test` o mock usa o fator de `api`
(o pipeline mock precisa conseguir exercitar todos os caminhos localmente). Sem histórico
o máximo é 0.40 e sem dias de histórico (só snapshots de poucas horas) é 0.60 — ambos
abaixo do limiar de auto (0.70). Na avaliação inline o frescor é sempre 1.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_FLOOR, Decimal

from app.curation.config import CONFIDENCE_COMPONENTS, ScoringConfig
from app.curation.facts import SnapshotFacts
from app.curation.score import ONE, ZERO, clamp01, q4

TWO_PLACES = Decimal("0.01")
MOCK_AS_API_ENVS = frozenset({"local", "test"})


@dataclass(frozen=True)
class Confidence:
    total: Decimal
    components: dict[str, Decimal]
    source_factor: Decimal


def _source_factor(facts: SnapshotFacts, cfg: ScoringConfig, app_env: str) -> Decimal:
    factors = cfg.confidence.source_factor
    source = facts.source
    if source == "mock" and app_env in MOCK_AS_API_ENVS:
        source = "api"
    return getattr(factors, source, factors.mock)


def compute_confidence(
    facts: SnapshotFacts, cfg: ScoringConfig, *, now: datetime, app_env: str
) -> Confidence:
    params = cfg.confidence
    history = facts.history
    age_s = Decimal(max(0, int((now - facts.observed_at).total_seconds())))
    max_age_s = Decimal(cfg.gates.max_price_age_minutes * 60)
    weights = params.completeness
    completeness = (
        (weights.shipping if facts.shipping_cost is not None else ZERO)
        + (weights.seller if facts.seller_known else ZERO)
        + (weights.rating if facts.rating is not None else ZERO)
    )
    match = params.product_match
    if facts.product_id is None:
        product = match.no_product
    elif facts.peer_prices:
        product = match.with_peers
    else:
        product = match.product_alone

    raw = {
        "history_days": Decimal(history.history_days) / params.target_history_days,
        "snapshots": Decimal(history.snapshot_count) / params.target_snapshots,
        "freshness": ONE - age_s / max_age_s,
        "completeness": completeness,
        "product_match": product,
    }
    components = {name: q4(clamp01(raw[name])) for name in CONFIDENCE_COMPONENTS}
    factor = _source_factor(facts, cfg, app_env)
    weighted = sum((components[n] * params.weights[n] for n in CONFIDENCE_COMPONENTS), ZERO)
    total = clamp01(weighted * factor).quantize(TWO_PLACES, rounding=ROUND_FLOOR)
    return Confidence(total=total, components=components, source_factor=factor)
