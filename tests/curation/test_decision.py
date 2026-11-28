"""Regra de decisão: approved / review / rejected (design §8)."""

from decimal import Decimal

import pytest

from app.curation.decision import decide
from app.curation.reasons import Reason
from tests.curation.factories import CFG

R = Reason


@pytest.mark.parametrize(
    ("gates", "score", "confidence", "history", "status", "reasons"),
    # histórico ≥ 3 snapshots vem com 30 dias; abaixo disso, 0 dias
    [
        pytest.param([R.ACCESSORY], 95, "0.99", 50, "rejected", [R.ACCESSORY], id="gate"),
        pytest.param([], 85, "0.80", 5, "approved", [], id="auto"),
        pytest.param([], 80, "0.70", 3, "approved", [], id="auto-limits"),
        pytest.param(
            [],
            85,
            "0.80",
            2,
            "review",
            [R.INSUFFICIENT_HISTORY, R.INSUFFICIENT_HISTORY_DAYS],
            id="auto-no-history",
        ),
        pytest.param([], 85, "0.69", 5, "review", [R.LOW_CONFIDENCE], id="low-confidence"),
        pytest.param([], 79, "0.90", 5, "review", [R.SCORE_BELOW_AUTO], id="review-band"),
        pytest.param([], 60, "0.90", 5, "review", [R.SCORE_BELOW_AUTO], id="review-limit"),
        pytest.param(
            [],
            40,
            "0.30",
            0,
            "review",
            [
                R.LOW_CONFIDENCE,
                R.INSUFFICIENT_HISTORY,
                R.INSUFFICIENT_HISTORY_DAYS,
                R.SCORE_BELOW_AUTO,
            ],
            id="low-conf-low-score",
        ),
        pytest.param([], 59, "0.70", 5, "rejected", [R.LOW_SCORE], id="low-score"),
        pytest.param([], 40, "0.90", 1, "rejected", [R.LOW_SCORE], id="low-score-no-hist"),
    ],
)
def test_decide(gates, score, confidence, history, status, reasons):
    got = decide(
        gates=gates,
        score=score,
        confidence=Decimal(confidence),
        history_snapshots=history,
        history_days=30 if history >= 3 else 0,
        cfg=CFG,
    )
    assert got == (status, reasons)


@pytest.mark.parametrize(("days", "status"), [(6, "review"), (7, "approved")])
def test_history_days_required_for_auto(days, status):
    got = decide(
        gates=[],
        score=90,
        confidence=Decimal("0.90"),
        history_snapshots=10,
        history_days=days,
        cfg=CFG,
    )
    assert got[0] == status
    if status == "review":
        assert got[1] == [R.INSUFFICIENT_HISTORY_DAYS]


def test_never_approved_without_history_even_with_max_values():
    status, _ = decide(gates=[], score=100, confidence=Decimal("1"), history_snapshots=0, cfg=CFG)
    assert status != "approved"


@pytest.mark.parametrize(
    ("score", "confidence", "status", "reasons"),
    [
        pytest.param(95, "0.95", "review", [R.SUSPICIOUS_DISCOUNT], id="would-approve"),
        pytest.param(40, "0.95", "rejected", [R.LOW_SCORE], id="low-score-stays-rejected"),
    ],
)
def test_blockers_prevent_approval_but_never_reject(score, confidence, status, reasons):
    got = decide(
        gates=[],
        score=score,
        confidence=Decimal(confidence),
        history_snapshots=10,
        history_days=30,
        cfg=CFG,
        blockers=[R.SUSPICIOUS_DISCOUNT],
    )
    assert got == (status, reasons)
