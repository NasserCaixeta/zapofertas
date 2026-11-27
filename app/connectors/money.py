"""Parsing de valores monetários vindos de APIs (strings BR/US, centavos, micros)."""

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

MoneyUnit = Literal["unit", "cents", "micros"]

_CENTS = Decimal("0.01")
_SCALE: dict[str, Decimal] = {
    "unit": Decimal(1),
    "cents": Decimal(100),
    "micros": Decimal(1_000_000),
}
_NUMERIC_RE = re.compile(r"^-?\d+(\.\d+)?$")


def _normalize_str(value: str) -> str | None:
    """Converte '1.299,90' / '1,299.90' / 'R$ 1.299' em '1299.90' / '1299'."""
    s = value.replace("R$", "").replace("\xa0", "").replace(" ", "").strip()
    if not s:
        return None
    has_dot, has_comma = "." in s, "," in s
    if has_dot and has_comma:
        # O último separador é o decimal; o outro é de milhar.
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif has_comma:
        if s.count(",") > 1:
            return None
        s = s.replace(",", ".")  # vírgula sozinha é decimal (pt-BR)
    elif has_dot:
        parts = s.split(".")
        # Vários pontos, ou um ponto seguido de exatamente 3 dígitos: separador de milhar
        # (preço com 3 casas decimais não existe na prática).
        if len(parts) > 2 or len(parts[1]) == 3:
            if not all(p.isdigit() for p in parts[1:]) or any(len(p) != 3 for p in parts[1:]):
                return None
            s = "".join(parts)
    return s if _NUMERIC_RE.match(s) else None


def parse_money(
    value: str | int | float | Decimal | None, *, unit: MoneyUnit = "unit"
) -> Decimal | None:
    """Devolve `Decimal` com 2 casas (ROUND_HALF_UP) ou `None` se inválido/negativo.

    Nunca devolve `float` e nunca levanta para entradas malformadas.
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        if isinstance(value, Decimal):
            amount = value
        elif isinstance(value, int):
            amount = Decimal(value)
        elif isinstance(value, float):
            amount = Decimal(str(value))
        elif isinstance(value, str):
            normalized = _normalize_str(value)
            if normalized is None:
                return None
            amount = Decimal(normalized)
        else:
            return None
        if not amount.is_finite():
            return None
        amount = amount / _SCALE[unit]
        if amount < 0:
            return None
        return amount.quantize(_CENTS, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, KeyError):
        return None
