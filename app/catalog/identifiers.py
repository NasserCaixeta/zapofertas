"""Identificadores fortes de produto (design §7): só eles fazem matching entre listings.

- `ean`/`gtin` → tipo `gtin`, 14 dígitos (zero à esquerda), dígito verificador GS1 válido;
  EAN-8, UPC-A (12), EAN-13 e GTIN-14 do mesmo item coincidem.
- `asin` → 10 alfanuméricos, maiúsculo.
- `mpn` → só com marca, valor `"<marca>|<mpn>"` minúsculo (MPN sozinho colide entre marcas).
- Demais chaves (`shopee_item`, `ae_product`, `mlb_catalog`, `sku`, ...) são ids do anúncio
  no marketplace, não do produto: ignoradas.
"""

import re
from collections.abc import Mapping

_GTIN_LENGTHS = {8, 12, 13, 14}
_ASIN_RE = re.compile(r"^[A-Z0-9]{10}$")
_SEPARATORS_RE = re.compile(r"[\s\-.]")


def _gtin_check_digit_ok(digits: str) -> bool:
    body, check = digits[:-1], int(digits[-1])
    # Pesos 3,1,3,1... a partir do dígito mais à direita do corpo.
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


def normalize_gtin(value: str) -> str | None:
    digits = _SEPARATORS_RE.sub("", value)
    if not digits.isdigit() or len(digits) not in _GTIN_LENGTHS or not digits.strip("0"):
        return None
    if not _gtin_check_digit_ok(digits):
        return None
    return digits.zfill(14)


def _collapse(value: str) -> str:
    return " ".join(value.split()).lower()


def strong_identifiers(identifiers: Mapping[str, str], brand: str | None = None) -> dict[str, str]:
    result: dict[str, str] = {}
    for key in ("gtin", "ean"):
        raw = identifiers.get(key)
        if raw and "gtin" not in result and (gtin := normalize_gtin(str(raw))):
            result["gtin"] = gtin

    asin = str(identifiers.get("asin") or "").strip().upper()
    if _ASIN_RE.match(asin):
        result["asin"] = asin

    mpn = _collapse(str(identifiers.get("mpn") or ""))
    brand_value = _collapse(str(brand or identifiers.get("brand") or ""))
    if mpn and brand_value:
        result["mpn"] = f"{brand_value}|{mpn}"
    return result
