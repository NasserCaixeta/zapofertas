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
from statistics import median

from app.curation.config import CategoryRules, ScoringConfig, normalize_text
from app.curation.facts import SnapshotFacts
from app.curation.reasons import Reason


def _word_with_plural(word: str) -> str:
    """Palavra (já sem acento) + plural pt-BR opcional: -s/-es; "-ão" → -ões/-ães/-ãos."""
    if word.endswith("ao"):
        return re.escape(word[:-2]) + "(?:ao|oes|aes|aos)"
    return re.escape(word) + "(?:s|es)?"


def _term_pattern(term: str) -> str:
    return r"\s+".join(_word_with_plural(w) for w in term.split())


@lru_cache(maxsize=256)
def _accessory_pattern(terms: tuple[str, ...]) -> re.Pattern[str] | None:
    if not terms:
        return None
    alternatives = "|".join(_term_pattern(t) for t in sorted(terms, key=len, reverse=True))
    # Termo inteiro (com plural): "capa"/"capas" casam, "capacidade" não.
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


def check_approval_blockers(
    facts: SnapshotFacts, rules: CategoryRules, cfg: ScoringConfig
) -> list[Reason]:
    """Sinais que impedem `approved` (deal vai para `review`), mas nunca rejeitam sozinhos.

    - `suspicious_discount`: desconto sobre a referência própria (menor mediana 30/90d
      anterior) acima de `max_auto_discount_pct`, ou preço abaixo de `min_peer_ratio` ×
      mediana dos pares — o perfil de um preço errado, que precisa de olho humano;
    - `above_peer_median`: há pares e o preço final é maior que a mediana deles;
    - `unknown_seller`: anúncio sem vendedor identificado;
    - `missing_sane_price`: a categoria não define `min_sane_price` (o default global é só
      uma rede de segurança, não um piso calibrado).
    """
    p = facts.comparable_price
    found: list[Reason] = []
    medians = [m for m in (facts.history.median_30d, facts.history.median_90d) if m]
    peer_median = median(facts.peer_prices) if facts.peer_prices else None
    suspicious = bool(medians) and (min(medians) - p) / min(medians) > rules.max_auto_discount_pct
    if peer_median is not None and p < cfg.approval_blockers.min_peer_ratio * peer_median:
        suspicious = True
    if suspicious:
        found.append(Reason.SUSPICIOUS_DISCOUNT)
    if peer_median is not None and p > peer_median:
        found.append(Reason.ABOVE_PEER_MEDIAN)
    if not facts.seller_known:
        found.append(Reason.UNKNOWN_SELLER)
    if not rules.has_sane_price:
        found.append(Reason.MISSING_SANE_PRICE)
    return found
