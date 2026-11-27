"""Parsing de valores monetários e de avaliações vindos de APIs.

`parse_money` nunca devolve `float` e nunca levanta para entrada malformada: devolve
`Decimal` com 2 casas (ROUND_HALF_UP) ou `None`.

Separadores em strings:
- `decimal_sep` informado (recomendado para APIs com formato conhecido): o outro caractere
  é sempre separador de milhar, validado em blocos de 3 dígitos; interpretação determinística.
- sem `decimal_sep` (heurística): com `.` e `,` o último é o decimal; um único tipo de
  separador ocorrendo uma vez seguido de exatamente 3 dígitos (`"1.299"`, `"0.299"`) é
  ambíguo → `None`; várias ocorrências do mesmo separador → milhar.
"""

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

MoneyUnit = Literal["unit", "cents", "micros"]
DecimalSep = Literal[".", ","]

_CENTS = Decimal("0.01")
_SCALE: dict[str, Decimal] = {
    "unit": Decimal(1),
    "cents": Decimal(100),
    "micros": Decimal(1_000_000),
}
# Teto de NUMERIC(12,2).
MAX_MONEY = Decimal("9999999999.99")

_INT_GROUPED_RE = re.compile(r"^\d{1,3}(\d{3})*$")
_DIGITS_RE = re.compile(r"^\d+$")
_NUMERIC_RE = re.compile(r"^-?\d+(\.\d+)?$")


def _join_thousands(int_part: str, thousands_sep: str) -> str | None:
    """Valida '1.299.900' (blocos de 3) e devolve '1299900'; sem separador, só dígitos."""
    if thousands_sep not in int_part:
        return int_part if _DIGITS_RE.match(int_part) else None
    groups = int_part.split(thousands_sep)
    if not (1 <= len(groups[0]) <= 3) or not all(g.isdigit() for g in groups):
        return None
    if any(len(g) != 3 for g in groups[1:]):
        return None
    return "".join(groups)


def _split_with_sep(s: str, decimal_sep: str) -> str | None:
    thousands_sep = "," if decimal_sep == "." else "."
    if s.count(decimal_sep) > 1:
        return None
    int_part, _, frac = s.partition(decimal_sep)
    if decimal_sep in s and not _DIGITS_RE.match(frac):
        return None
    joined = _join_thousands(int_part, thousands_sep)
    if joined is None or not joined:
        return None
    return f"{joined}.{frac}" if frac else joined


def _normalize_str(value: str, decimal_sep: DecimalSep | None) -> str | None:
    s = value.replace("R$", "").replace("\xa0", "").replace(" ", "").strip()
    negative = s.startswith("-")
    if negative:
        s = s[1:]
    if not s:
        return None
    if decimal_sep is not None:
        result = _split_with_sep(s, decimal_sep)
    else:
        has_dot, has_comma = "." in s, "," in s
        if has_dot and has_comma:
            sep: DecimalSep = "," if s.rfind(",") > s.rfind(".") else "."
            result = _split_with_sep(s, sep)
        elif has_dot or has_comma:
            sep_char = "." if has_dot else ","
            if s.count(sep_char) == 1:
                frac = s.split(sep_char)[1]
                if len(frac) == 3:
                    return None  # ambíguo: milhar ou 3 casas decimais
                result = _split_with_sep(s, sep_char)  # type: ignore[arg-type]
            else:
                other: DecimalSep = "," if sep_char == "." else "."
                result = _split_with_sep(s, other)  # todas as ocorrências são milhar
        else:
            result = s if _DIGITS_RE.match(s) else None
    if result is None or not _NUMERIC_RE.match(result):
        return None
    return f"-{result}" if negative else result


def _to_decimal(value: object, decimal_sep: DecimalSep | None) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        amount = value
    elif isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, float):
        amount = Decimal(str(value))
    elif isinstance(value, str):
        normalized = _normalize_str(value, decimal_sep)
        if normalized is None:
            return None
        amount = Decimal(normalized)
    else:
        return None
    return amount if amount.is_finite() else None


def parse_money(
    value: str | int | float | Decimal | None,
    *,
    unit: MoneyUnit = "unit",
    decimal_sep: DecimalSep | None = None,
) -> Decimal | None:
    """Devolve `Decimal` com 2 casas ou `None` (inválido, ambíguo, negativo ou > teto)."""
    try:
        amount = _to_decimal(value, decimal_sep)
        if amount is None:
            return None
        amount = amount / _SCALE[unit]
        if amount < 0:
            return None
        amount = amount.quantize(_CENTS, rounding=ROUND_HALF_UP)
        return amount if amount <= MAX_MONEY else None
    except (InvalidOperation, ValueError, KeyError):
        return None


def parse_rating(
    value: str | int | float | Decimal | None, *, scale_max: Decimal = Decimal("5")
) -> Decimal | None:
    """Avaliação na faixa 0..scale_max com 2 casas (ROUND_HALF_UP), ou `None`.

    Strings usam `.` como separador decimal (formato das APIs).
    """
    try:
        amount = _to_decimal(value, ".")
        if amount is None or amount < 0:
            return None
        amount = amount.quantize(_CENTS, rounding=ROUND_HALF_UP)
        return amount if amount <= scale_max else None
    except (InvalidOperation, ValueError):
        return None
