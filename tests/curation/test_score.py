"""Componentes do Deal Score (0..1, 4 casas) e total inteiro (design §8)."""

from decimal import Decimal

import pytest

from app.curation.config import COMPONENTS
from app.curation.score import score_components, total_score
from tests.curation.factories import CFG, make_facts, make_stats, rich_stats, rules

D = Decimal


def comp(name, **overrides):
    return score_components(make_facts(**overrides), rules(), CFG)[name]


def priced(p: str, **overrides):
    return {"price": D(p), "comparable_price": D(p), **overrides}


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        pytest.param(priced("850.00", history=rich_stats()), "0.5000", id="15pct"),
        pytest.param(priced("700.00", history=rich_stats()), "1.0000", id="30pct-cap"),
        pytest.param(priced("600.00", history=rich_stats()), "1.0000", id="40pct-clamped"),
        pytest.param(priced("1100.00", history=rich_stats()), "0.0000", id="above-median"),
        pytest.param(
            priced("810.00", history=rich_stats(median_90d=D("900.00"))),
            "0.3333",
            id="min-of-medians",
        ),
        pytest.param(
            priced("850.00", history=rich_stats(median_30d=None)), "0.5000", id="only-90d"
        ),
        pytest.param(priced("850.00"), "0.0000", id="no-history-no-list"),
        pytest.param(
            priced("3999.00", list_price=D("5499.00")), "0.2273", id="no-history-list-weak"
        ),
        pytest.param(priced("100.00", list_price=D("1000.00")), "0.2500", id="list-capped"),
        pytest.param(
            priced("850.00", list_price=D("5000.00"), history=rich_stats()),
            "0.5000",
            id="median-beats-list",
        ),
        pytest.param(
            priced("1000.00", list_price=D("900.00"), history=rich_stats()),
            "0.0000",
            id="list-below-price",
        ),
    ],
)
def test_discount_vs_median(overrides, expected):
    assert comp("discount_vs_median", **overrides) == D(expected)


def test_discount_uses_final_price_not_base_price():
    # preço base 800, mas frete/impostos levam o final a 1000: sem desconto real
    facts = {"price": D("800.00"), "comparable_price": D("1000.00"), "history": rich_stats()}
    assert comp("discount_vs_median", **facts) == D("0")


@pytest.mark.parametrize(
    ("price", "history", "expected"),
    [
        pytest.param("990.00", rich_stats(), "1.0000", id="below-min"),
        pytest.param("1000.00", rich_stats(), "1.0000", id="at-min"),
        pytest.param("1075.00", rich_stats(), "0.5000", id="half-decay"),
        pytest.param("1150.00", rich_stats(), "0.0000", id="decay-end"),
        pytest.param("1300.00", rich_stats(), "0.0000", id="far"),
        pytest.param("500.00", make_stats(), "0.0000", id="no-history"),
    ],
)
def test_historical_low(price, history, expected):
    assert comp("historical_low", **priced(price, history=history)) == D(expected)


@pytest.mark.parametrize(
    ("price", "product_id", "peers", "expected"),
    [
        pytest.param("1000.00", 7, ("900", "1000", "1000", "1200"), "0.5000", id="mid"),
        pytest.param("800.00", 7, ("900", "1000"), "1.0000", id="cheapest"),
        pytest.param("1300.00", 7, ("900", "1000"), "0.0000", id="most-expensive"),
        pytest.param("1000.00", 7, ("1000",), "0.5000", id="tie"),
        pytest.param("1000.00", 7, (), "0.5000", id="product-alone-neutral"),
        pytest.param("1000.00", None, (), "0.5000", id="no-product-neutral"),
    ],
)
def test_cross_listing(price, product_id, peers, expected):
    overrides = priced(price, product_id=product_id, peer_prices=tuple(D(p) for p in peers))
    assert comp("cross_listing", **overrides) == D(expected)


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        pytest.param({"seller_known": False, "seller_official": False}, "0.3000", id="unknown"),
        pytest.param({"seller_official": True}, "1.0000", id="official"),
        pytest.param(
            {"seller_official": False, "seller_reputation": D("75")}, "0.7500", id="reputation"
        ),
        pytest.param({"seller_official": False}, "0.5000", id="default"),
    ],
)
def test_seller(overrides, expected):
    assert comp("seller", **overrides) == D(expected)


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        pytest.param(
            {"rating": D("4.80"), "rating_count": None, "sold_count": 4100}, "0.8304", id="sold"
        ),
        pytest.param({"rating": D("4.80"), "rating_count": 500}, "0.8364", id="count"),
        pytest.param({"rating": None, "rating_count": None}, "0.5333", id="no-rating-prior"),
        pytest.param({"rating": D("4.80"), "rating_count": 0}, "0.5333", id="zero-votes"),
        pytest.param({"rating": D("3.00"), "rating_count": 100000}, "0.0000", id="bad-many"),
        pytest.param({"rating": D("5.00"), "rating_count": 1}, "0.5425", id="perfect-few"),
    ],
)
def test_rating_bayesian(overrides, expected):
    assert comp("rating", **overrides) == D(expected)


def test_rating_prior_per_category():
    facts = make_facts(rating=None, rating_count=None)
    smart = score_components(facts, CFG.for_category("smartphones", {}), CFG)["rating"]
    assert smart == D("0.6000")  # prior 4.4 → (4.4 − 3.5) / 1.5


def test_category_relevance_from_rules():
    facts = make_facts()
    assert score_components(facts, CFG.for_category("placas-de-video", {}), CFG)[
        "category_relevance"
    ] == D("1.0000")
    assert score_components(facts, CFG.for_category("perifericos-outros", {}), CFG)[
        "category_relevance"
    ] == D("0.4000")


@pytest.mark.parametrize(
    ("shipping", "expected"),
    [
        pytest.param(None, "0.3000", id="unknown"),
        pytest.param("0.00", "1.0000", id="free"),
        pytest.param("50.00", "0.5000", id="5pct"),
        pytest.param("150.00", "0.0000", id="15pct"),
    ],
)
def test_shipping(shipping, expected):
    value = D(shipping) if shipping is not None else None
    assert comp("shipping", shipping_cost=value) == D(expected)


def test_components_have_all_keys_and_are_bounded():
    result = score_components(make_facts(history=rich_stats()), rules(), CFG)
    assert tuple(result) == COMPONENTS
    assert all(D(0) <= v <= D(1) and v == v.quantize(D("0.0001")) for v in result.values())


def test_total_is_floor_of_weighted_sum():
    components = dict.fromkeys(COMPONENTS, D("0"))
    components["discount_vs_median"] = D("0.9999")  # 29.997
    components["shipping"] = D("0.9999")  # 4.9995 → 34.9965
    assert total_score(components, CFG.weights) == 34


def test_total_deterministic_and_bounded():
    assert total_score(dict.fromkeys(COMPONENTS, D("1")), CFG.weights) == 100
    assert total_score(dict.fromkeys(COMPONENTS, D("0")), CFG.weights) == 0
    facts = make_facts(history=rich_stats(), price=D("850.00"), comparable_price=D("850.00"))
    first = total_score(score_components(facts, rules(), CFG), CFG.weights)
    assert all(
        total_score(score_components(facts, rules(), CFG), CFG.weights) == first for _ in range(5)
    )


def test_list_price_alone_cannot_reach_review():
    facts = make_facts(
        price=D("100.00"),
        comparable_price=D("100.00"),
        list_price=D("1000.00"),
        rating=D("5.00"),
        rating_count=1_000_000,
    )
    total = total_score(score_components(facts, rules(), CFG), CFG.weights)
    assert total < CFG.thresholds.review_min_score
