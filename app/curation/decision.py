"""Regra de decisão do design §8.

- qualquer hard gate → `rejected` (motivos = gates);
- bloqueios de aprovação (`suspicious_discount`, `above_peer_median`, ...) impedem
  `approved`, mas não rejeitam: o deal segue a regra abaixo como se não fosse aprovável;
- `score ≥ auto_min_score` e `confiança ≥ auto_min_confidence` e histórico anterior com ao
  menos `auto_min_history_snapshots` snapshots cobrindo `auto_min_history_days` dias →
  `approved`;
- `score ≥ review_min_score` ou confiança baixa (`< auto_min_confidence`) → `review`, com os
  motivos que impediram a aprovação;
- senão → `rejected` (`low_score`).

`review` não publica no MVP: fica registrado para calibrar os limiares (fase 9).
"""

from collections.abc import Sequence
from decimal import Decimal
from typing import Literal

from app.curation.config import ScoringConfig
from app.curation.reasons import Reason

DealStatus = Literal["approved", "review", "rejected"]


def decide(
    *,
    gates: Sequence[Reason],
    score: int,
    confidence: Decimal,
    history_snapshots: int,
    cfg: ScoringConfig,
    history_days: int = 0,
    blockers: Sequence[Reason] = (),
) -> tuple[DealStatus, list[Reason]]:
    if gates:
        return "rejected", list(gates)
    t = cfg.thresholds
    low_confidence = confidence < t.auto_min_confidence
    short_history = history_snapshots < t.auto_min_history_snapshots
    short_days = history_days < t.auto_min_history_days
    below_auto = score < t.auto_min_score
    if not (low_confidence or short_history or short_days or below_auto or blockers):
        return "approved", []
    if score >= t.review_min_score or low_confidence:
        reasons = list(blockers) + [
            reason
            for reason, applies in (
                (Reason.LOW_CONFIDENCE, low_confidence),
                (Reason.INSUFFICIENT_HISTORY, short_history),
                (Reason.INSUFFICIENT_HISTORY_DAYS, short_days),
                (Reason.SCORE_BELOW_AUTO, below_auto),
            )
            if applies
        ]
        return "review", reasons
    return "rejected", [Reason.LOW_SCORE]
