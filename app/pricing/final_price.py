"""Preço final comparável (design §8): cupom público + frete + impostos de importação.

Impostos (compra internacional, Remessa Conforme), todos os parâmetros vêm de `Settings`:

- valor aduaneiro = preço base (com cupom, se houver) + frete, em BRL;
- II = valor × `ii_rate_below` se valor em USD ≤ `ii_threshold_usd` (limite inclusivo);
  senão `max(0, valor × ii_rate_above − ii_deduction_usd × usd_brl)`;
- ICMS calculado "por dentro" (a alíquota incide sobre a própria base):
  ICMS = (valor + II) × icms / (1 − icms);
- câmbio estático `usd_brl` (sem cotação online nesta fase).
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.config import Settings

CENT = Decimal("0.01")


def quantize_money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class PricingConfig:
    usd_brl: Decimal
    reference_uf: str
    icms_rate: Decimal
    ii_threshold_usd: Decimal
    ii_rate_below: Decimal
    ii_rate_above: Decimal
    ii_deduction_usd: Decimal

    @classmethod
    def from_settings(cls, s: "Settings") -> "PricingConfig":
        return cls(
            usd_brl=s.usd_brl,
            reference_uf=s.tax_reference_uf,
            icms_rate=s.tax_icms_rate,
            ii_threshold_usd=s.tax_ii_threshold_usd,
            ii_rate_below=s.tax_ii_rate_below,
            ii_rate_above=s.tax_ii_rate_above,
            ii_deduction_usd=s.tax_ii_deduction_usd,
        )


@dataclass(frozen=True)
class PriceBreakdown:
    estimated_taxes: Decimal | None
    final_price: Decimal


def estimate_import_taxes(
    customs_value_brl: Decimal, cfg: PricingConfig, *, customs_value_usd: Decimal | None = None
) -> Decimal:
    """`customs_value_usd`: valor original em USD, quando o item veio em USD.

    Sem ele, o valor em USD é a conversão do BRL arredondada a centavos — sem o
    arredondamento, um item de US$ 50,00 convertido com câmbio "quebrado" (5,4321 →
    R$ 271,61) voltaria como US$ 50,0009 e sairia da faixa isenta.
    """
    value = customs_value_brl
    usd = customs_value_usd if customs_value_usd is not None else value / cfg.usd_brl
    if quantize_money(usd) <= cfg.ii_threshold_usd:
        ii = value * cfg.ii_rate_below
    else:
        ii = max(Decimal("0"), value * cfg.ii_rate_above - cfg.ii_deduction_usd * cfg.usd_brl)
    icms = (value + ii) * cfg.icms_rate / (1 - cfg.icms_rate)
    return quantize_money(ii + icms)


def compute_final_price(
    *,
    price: Decimal,
    price_with_coupon: Decimal | None,
    shipping_cost: Decimal | None,
    international: bool,
    cfg: PricingConfig,
    customs_value_usd: Decimal | None = None,
) -> PriceBreakdown:
    base = price_with_coupon if price_with_coupon is not None else price
    customs_value = base + (shipping_cost or Decimal("0"))
    taxes = (
        estimate_import_taxes(customs_value, cfg, customs_value_usd=customs_value_usd)
        if international
        else None
    )
    return PriceBreakdown(
        estimated_taxes=taxes,
        final_price=quantize_money(customs_value + (taxes or Decimal("0"))),
    )
