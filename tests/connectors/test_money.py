from decimal import Decimal

import pytest

from app.connectors.money import parse_money, parse_rating


@pytest.mark.parametrize(
    "raw,unit,sep,expected",
    [
        ("1.299,90", "unit", None, Decimal("1299.90")),
        ("1299.90", "unit", None, Decimal("1299.90")),
        ("R$ 1.299,90", "unit", None, Decimal("1299.90")),
        (129990, "cents", None, Decimal("1299.90")),
        (1299900000, "micros", None, Decimal("1299.90")),
        ("abc", "unit", None, None),
        (None, "unit", None, None),
        ("-5", "unit", None, None),
        (0.1 + 0.2, "unit", None, Decimal("0.30")),
        ("R$\xa01.299,90", "unit", None, Decimal("1299.90")),
        ("1,299.90", "unit", None, Decimal("1299.90")),
        ("12.345.678,9", "unit", None, Decimal("12345678.90")),
        ("1.299.900", "unit", None, Decimal("1299900.00")),
        ("1,299,900", "unit", None, Decimal("1299900.00")),
        ("49,9", "unit", None, Decimal("49.90")),
        ("  199  ", "unit", None, Decimal("199.00")),
        ("0", "unit", None, Decimal("0.00")),
        (Decimal("10.005"), "unit", None, Decimal("10.01")),
        ("129990", "cents", None, Decimal("1299.90")),
        (1299, "unit", None, Decimal("1299.00")),
        ("", "unit", None, None),
        ("1.2.3,4,5", "unit", None, None),
        ("NaN", "unit", None, None),
        ("Infinity", "unit", None, None),
        (float("nan"), "unit", None, None),
        (True, "unit", None, None),
        (-1, "cents", None, None),
        # Ambíguos sem decimal_sep (um separador seguido de exatamente 3 dígitos) → None
        ("1.299", "unit", None, None),
        ("1299.900", "unit", None, None),
        ("0.299", "unit", None, None),
        ("12.345", "unit", None, None),
        ("1,299", "unit", None, None),
        # Agrupamento de milhar inválido → None
        ("1.29.900", "unit", None, None),
        ("12,34.50", "unit", None, None),
        # Com decimal_sep a interpretação é determinística
        ("1299.900", "unit", ".", Decimal("1299.90")),
        ("0.299", "unit", ".", Decimal("0.30")),
        ("12.345", "unit", ".", Decimal("12.35")),
        ("1,299.90", "unit", ".", Decimal("1299.90")),
        ("1,299", "unit", ".", Decimal("1299.00")),
        ("1.299,90", "unit", ".", None),
        ("12,34.5", "unit", ".", None),
        ("1.299", "unit", ",", Decimal("1299.00")),
        ("12.345", "unit", ",", Decimal("12345.00")),
        ("1,299", "unit", ",", Decimal("1.30")),
        ("1.299,90", "unit", ",", Decimal("1299.90")),
        ("1.29,90", "unit", ",", None),
        ("1,2,3", "unit", ",", None),
        # Teto NUMERIC(12,2)
        ("9999999999.99", "unit", ".", Decimal("9999999999.99")),
        ("10000000000.00", "unit", ".", None),
        (10**13, "cents", None, None),
    ],
)
def test_parse_money(raw, unit, sep, expected):
    result = parse_money(raw, unit=unit, decimal_sep=sep)
    assert result == expected
    if expected is not None:
        assert isinstance(result, Decimal) and result.as_tuple().exponent == -2


def test_parse_money_never_returns_float():
    assert isinstance(parse_money(19.9), Decimal)


def test_parse_money_decimal_sep_is_keyword_only():
    with pytest.raises(TypeError):
        parse_money("1.0", "unit", ".")  # type: ignore[misc]


@pytest.mark.parametrize(
    "raw,scale,expected",
    [
        ("4.875", Decimal("5"), Decimal("4.88")),
        ("4.8", Decimal("5"), Decimal("4.80")),
        (Decimal("4.5"), Decimal("5"), Decimal("4.50")),
        (5, Decimal("5"), Decimal("5.00")),
        ("0", Decimal("5"), Decimal("0.00")),
        ("5.01", Decimal("5"), None),
        ("-1", Decimal("5"), None),
        ("abc", Decimal("5"), None),
        (None, Decimal("5"), None),
        (True, Decimal("5"), None),
        ("NaN", Decimal("5"), None),
        ("96.5", Decimal("100"), Decimal("96.50")),
        ("100.1", Decimal("100"), None),
        (4.875, Decimal("5"), Decimal("4.88")),
    ],
)
def test_parse_rating(raw, scale, expected):
    assert parse_rating(raw, scale_max=scale) == expected
