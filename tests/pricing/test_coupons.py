from decimal import Decimal

import pytest
from structlog.testing import capture_logs

import app.models  # noqa: F401 — configura os mappers
from app.curation.models import Coupon
from app.pricing.coupons import apply_coupon


def _coupon(**kw) -> Coupon:
    return Coupon(code="X", is_public=True, data_origin="mock", **kw)


def test_value_coupon_applies():
    assert apply_coupon(Decimal("100.00"), _coupon(discount_value=Decimal("30"))) == Decimal(
        "70.00"
    )


def test_pct_coupon_applies():
    assert apply_coupon(Decimal("100.00"), _coupon(discount_pct=Decimal("15"))) == Decimal("85.00")


@pytest.mark.parametrize(
    "fields",
    [
        {"discount_value": Decimal("100.00")},  # zera o preço
        {"discount_value": Decimal("150.00")},  # negativo
        {"discount_value": Decimal("-5")},
        {"discount_pct": Decimal("100")},
        {"discount_pct": Decimal("120")},
        {"discount_pct": Decimal("-10")},
    ],
)
def test_invalid_coupon_not_applied_and_logged(fields):
    with capture_logs() as logs:
        assert apply_coupon(Decimal("100.00"), _coupon(**fields)) is None
    assert any(e["event"] == "coupon_invalid" for e in logs)


def test_min_order_not_met_is_not_invalid():
    with capture_logs() as logs:
        coupon = _coupon(discount_value=Decimal("10"), min_order=Decimal("200"))
        assert apply_coupon(Decimal("100.00"), coupon) is None
    assert not any(e["event"] == "coupon_invalid" for e in logs)
