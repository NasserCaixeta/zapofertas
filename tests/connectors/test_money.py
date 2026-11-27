from decimal import Decimal

import pytest

from app.connectors.money import parse_money


@pytest.mark.parametrize(
    "raw,unit,expected",
    [
        ("1.299,90", "unit", Decimal("1299.90")),
        ("1299.90", "unit", Decimal("1299.90")),
        ("R$ 1.299,90", "unit", Decimal("1299.90")),
        (129990, "cents", Decimal("1299.90")),
        (1299900000, "micros", Decimal("1299.90")),
        ("abc", "unit", None),
        (None, "unit", None),
        ("-5", "unit", None),
        (0.1 + 0.2, "unit", Decimal("0.30")),
        # extras
        ("R$\xa01.299,90", "unit", Decimal("1299.90")),
        ("1,299.90", "unit", Decimal("1299.90")),
        ("1.299", "unit", Decimal("1299.00")),
        ("12.345.678,9", "unit", Decimal("12345678.90")),
        ("49,9", "unit", Decimal("49.90")),
        ("  199  ", "unit", Decimal("199.00")),
        ("0", "unit", Decimal("0.00")),
        (Decimal("10.005"), "unit", Decimal("10.01")),
        ("129990", "cents", Decimal("1299.90")),
        (1299, "unit", Decimal("1299.00")),
        ("", "unit", None),
        ("1.2.3,4,5", "unit", None),
        ("NaN", "unit", None),
        ("Infinity", "unit", None),
        (float("nan"), "unit", None),
        (True, "unit", None),
        (-1, "cents", None),
    ],
)
def test_parse_money(raw, unit, expected):
    result = parse_money(raw, unit=unit)
    assert result == expected
    if expected is not None:
        assert isinstance(result, Decimal) and result.as_tuple().exponent == -2


def test_parse_money_never_returns_float():
    assert isinstance(parse_money(19.9), Decimal)
