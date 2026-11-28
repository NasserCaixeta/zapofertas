"""Hard gates (etapa 1 do design §8): rejeição com motivo, sem pontuação.

Todos os gates violados são devolvidos (não para no primeiro), na ordem do enum
`Reason` — o relatório de calibração precisa da distribuição completa.

Frete desconhecido (achado 4 da fase 3): em item internacional o imposto estimado foi
calculado sem o frete e o preço final fica subestimado → gate
`shipping_unknown_international`. Em item doméstico o preço final só deixa de somar o
frete → não rejeita; reduz a confiança (completude) e o componente de frete.
"""

import re
from datetime import datetime, timedelta
from functools import lru_cache

from app.curation.config import CategoryRules, ScoringConfig, normalize_text
from app.curation.facts import SnapshotFacts
from app.curation.reasons import Reason


@lru_cache(maxsize=256)
def _accessory_pattern(terms: tuple[str, ...]) -> re.Pattern[str] | None:
    if not terms:
        return None
    alternatives = "|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True))
    # Termo inteiro: "capa" não casa com "capacidade".
    return re.compile(rf"(?<![0-9a-z])(?:{alternatives})(?![0-9a-z])")


def is_accessory(title: str, terms: tuple[str, ...]) -> bool:
    pattern = _accessory_pattern(terms)
    return bool(pattern and pattern.search(normalize_text(title)))


def check_gates(
    facts: SnapshotFacts,
    rules: CategoryRules,
    cfg: ScoringConfig,
    *,
    now: datetime,
    app_env: str,
) -> list[Reason]:
    g = cfg.gates
    found: set[Reason] = set()
    if not facts.available:
        found.add(Reason.UNAVAILABLE)
    if now - facts.observed_at > timedelta(minutes=g.max_price_age_minutes):
        found.add(Reason.STALE_PRICE)
    if facts.data_origin == "mock" and app_env == "production":
        found.add(Reason.MOCK_IN_PRODUCTION)
    if facts.category_slug is None or not facts.category_active:
        found.add(Reason.OUT_OF_SCOPE_CATEGORY)
    if is_accessory(facts.title, rules.accessory_terms):
        found.add(Reason.ACCESSORY)
    if facts.item_price < rules.min_sane_price:
        found.add(Reason.BELOW_SANE_PRICE)
    if (
        not facts.seller_official
        and facts.seller_reputation is not None
        and facts.seller_reputation < g.min_seller_reputation
    ):
        found.add(Reason.LOW_SELLER_REPUTATION)
    if facts.coupon_still_valid is False:
        found.add(Reason.COUPON_EXPIRED)
    if facts.international and facts.shipping_cost is None:
        found.add(Reason.SHIPPING_UNKNOWN_INTERNATIONAL)
    return [r for r in Reason if r in found]
