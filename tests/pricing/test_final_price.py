from dataclasses import replace
from decimal import Decimal

from app.pricing.final_price import PricingConfig, compute_final_price, estimate_import_taxes

CFG = PricingConfig(
    usd_brl=Decimal("5.50"),
    reference_uf="SP",
    icms_rate=Decimal("0.18"),
    ii_threshold_usd=Decimal("50"),
    ii_rate_below=Decimal("0"),
    ii_rate_above=Decimal("0.60"),
    ii_deduction_usd=Decimal("20"),
)


def _final(**kw):
    args = {
        "price": Decimal("100.00"),
        "price_with_coupon": None,
        "shipping_cost": None,
        "international": False,
        "cfg": CFG,
    }
    return compute_final_price(**{**args, **kw})


def test_domestic_final_price_is_price_plus_shipping():
    r = _final(shipping_cost=Decimal("15.00"))
    assert r.final_price == Decimal("115.00") and r.estimated_taxes is None


def test_coupon_price_replaces_price():
    r = _final(price_with_coupon=Decimal("90.00"), shipping_cost=Decimal("0"))
    assert r.final_price == Decimal("90.00")


def test_unknown_shipping_is_not_added():
    assert _final().final_price == Decimal("100.00")


def test_international_below_threshold_only_icms():
    r = _final(price=Decimal("200.00"), international=True)
    assert r.estimated_taxes == Decimal("43.90")
    assert r.final_price == Decimal("243.90")


def test_international_above_threshold_ii_with_deduction():
    assert estimate_import_taxes(Decimal("550.00"), CFG) == Decimal("389.02")
    r = _final(price=Decimal("500.00"), shipping_cost=Decimal("50.00"), international=True)
    assert r.estimated_taxes == Decimal("389.02")
    assert r.final_price == Decimal("939.02")


def test_threshold_is_inclusive():
    # 275.00 / 5.50 = US$ 50 exatos → II 0; só ICMS: 275 × 0.18 / 0.82 = 60.37
    assert estimate_import_taxes(Decimal("275.00"), CFG) == Decimal("60.37")


def test_rates_come_from_config():
    cfg = replace(CFG, icms_rate=Decimal("0.20"))
    # 200 × 0.20 / 0.80 = 50.00
    assert estimate_import_taxes(Decimal("200.00"), cfg) == Decimal("50.00")


def test_results_are_decimal_with_two_places():
    r = _final(price=Decimal("199.99"), international=True)
    assert isinstance(r.final_price, Decimal) and r.final_price.as_tuple().exponent == -2


ODD = replace(CFG, usd_brl=Decimal("5.4321"))


def test_usd_value_is_rounded_to_cents_before_threshold():
    # US$ 50,00 × 5,4321 = 271,605 → 271,61 em BRL; 271,61 / 5,4321 = 50,0009 → deve ser isento
    taxes = estimate_import_taxes(Decimal("271.61"), ODD)
    assert taxes == (Decimal("271.61") * Decimal("0.18") / Decimal("0.82")).quantize(
        Decimal("0.01")
    )


def test_original_usd_value_wins_over_converted():
    assert estimate_import_taxes(
        Decimal("271.62"), ODD, customs_value_usd=Decimal("50.00")
    ) == estimate_import_taxes(Decimal("271.62"), replace(ODD, ii_rate_above=Decimal("0")))
    r = compute_final_price(
        price=Decimal("271.62"),
        price_with_coupon=None,
        shipping_cost=None,
        international=True,
        cfg=ODD,
        customs_value_usd=Decimal("50.00"),
    )
    assert r.final_price < Decimal("400")  # sem II de 60%
