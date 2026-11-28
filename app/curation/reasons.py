"""Códigos estáveis de motivo da curadoria (gravados em `deal.rejection_reasons`).

Os valores são contrato com o banco, o relatório e a calibração: nunca renomeie um
código existente; acrescente novos.
"""

from enum import StrEnum


class Reason(StrEnum):
    # Hard gates (design §8): qualquer um rejeita o deal.
    UNAVAILABLE = "unavailable"
    STALE_PRICE = "stale_price"
    MOCK_IN_PRODUCTION = "mock_in_production"
    OUT_OF_SCOPE_CATEGORY = "out_of_scope_category"
    ACCESSORY = "accessory"
    BELOW_SANE_PRICE = "below_sane_price"
    LOW_SELLER_REPUTATION = "low_seller_reputation"
    COUPON_EXPIRED = "coupon_expired"
    SHIPPING_UNKNOWN_INTERNATIONAL = "shipping_unknown_international"
    # Decisão (passou nos gates, mas não foi aprovado).
    LOW_SCORE = "low_score"
    LOW_CONFIDENCE = "low_confidence"
    INSUFFICIENT_HISTORY = "insufficient_history"
    SCORE_BELOW_AUTO = "score_below_auto"
    INSUFFICIENT_HISTORY_DAYS = "insufficient_history_days"
    # Bloqueios de aprovação: nunca rejeitam sozinhos; um deal que seria aprovado vai para
    # `review` (preço possivelmente errado ou pior que o de outras lojas).
    SUSPICIOUS_DISCOUNT = "suspicious_discount"
    ABOVE_PEER_MEDIAN = "above_peer_median"
    UNKNOWN_SELLER = "unknown_seller"
    MISSING_SANE_PRICE = "missing_sane_price"
    # Contrato com a fase 5: deal de um snapshot que não é mais o último avaliado do listing.
    SUPERSEDED = "superseded"


GATE_REASONS: frozenset[Reason] = frozenset(
    {
        Reason.UNAVAILABLE,
        Reason.STALE_PRICE,
        Reason.MOCK_IN_PRODUCTION,
        Reason.OUT_OF_SCOPE_CATEGORY,
        Reason.ACCESSORY,
        Reason.BELOW_SANE_PRICE,
        Reason.LOW_SELLER_REPUTATION,
        Reason.COUPON_EXPIRED,
        Reason.SHIPPING_UNKNOWN_INTERNATIONAL,
    }
)

BLOCKER_REASONS: frozenset[Reason] = frozenset(
    {
        Reason.SUSPICIOUS_DISCOUNT,
        Reason.ABOVE_PEER_MEDIAN,
        Reason.UNKNOWN_SELLER,
        Reason.MISSING_SANE_PRICE,
    }
)
