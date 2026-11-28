"""Hard gates (design §8): cada regra dispara exatamente seu código estável."""

from datetime import timedelta
from decimal import Decimal

import pytest

from app.curation.gates import check_gates
from app.curation.reasons import GATE_REASONS, Reason
from tests.curation.factories import CFG, NOW, make_facts, rules


def gates(facts=None, *, now=NOW, app_env="local", category_rules=None):
    return check_gates(
        facts or make_facts(),
        category_rules or rules(),
        CFG,
        now=now,
        app_env=app_env,
    )


def test_clean_item_passes():
    assert gates() == []


@pytest.mark.parametrize(
    ("overrides", "kwargs", "expected"),
    [
        pytest.param({"available": False}, {}, Reason.UNAVAILABLE, id="unavailable"),
        pytest.param(
            {"observed_at": NOW - timedelta(minutes=61)}, {}, Reason.STALE_PRICE, id="stale"
        ),
        pytest.param(
            {"data_origin": "mock", "source": "mock"},
            {"app_env": "production"},
            Reason.MOCK_IN_PRODUCTION,
            id="mock-prod",
        ),
        pytest.param({"category_slug": None}, {}, Reason.OUT_OF_SCOPE_CATEGORY, id="no-cat"),
        pytest.param(
            {"category_active": False}, {}, Reason.OUT_OF_SCOPE_CATEGORY, id="inactive-cat"
        ),
        pytest.param(
            {"title": "Suporte Antiqueda para Placa de Vídeo"}, {}, Reason.ACCESSORY, id="acc"
        ),
        pytest.param(
            {"price": Decimal("399.99"), "comparable_price": Decimal("399.99")},
            {},
            Reason.BELOW_SANE_PRICE,
            id="below-sane",
        ),
        pytest.param(
            {"price_with_coupon": Decimal("5.00"), "coupon_still_valid": True},
            {},
            Reason.BELOW_SANE_PRICE,
            id="below-sane-coupon",
        ),
        pytest.param(
            {"seller_official": False, "seller_reputation": Decimal("59.99")},
            {},
            Reason.LOW_SELLER_REPUTATION,
            id="seller",
        ),
        pytest.param(
            {"price_with_coupon": Decimal("900.00"), "coupon_still_valid": False},
            {},
            Reason.COUPON_EXPIRED,
            id="coupon",
        ),
        pytest.param(
            {"international": True, "shipping_cost": None},
            {},
            Reason.SHIPPING_UNKNOWN_INTERNATIONAL,
            id="intl-shipping",
        ),
    ],
)
def test_each_gate(overrides, kwargs, expected):
    assert gates(make_facts(**overrides), **kwargs) == [expected]
    assert expected in GATE_REASONS


@pytest.mark.parametrize(
    ("overrides", "kwargs"),
    [
        pytest.param({"observed_at": NOW - timedelta(minutes=60)}, {}, id="age-limit"),
        pytest.param({"price": Decimal("400.00")}, {}, id="sane-limit"),
        pytest.param(
            {"seller_official": False, "seller_reputation": Decimal("60")}, {}, id="rep-limit"
        ),
        pytest.param({"seller_official": False, "seller_reputation": None}, {}, id="rep-unknown"),
        pytest.param({"international": True, "shipping_cost": Decimal("0")}, {}, id="intl-known"),
        pytest.param(
            {"price_with_coupon": Decimal("900.00"), "coupon_still_valid": True}, {}, id="coupon"
        ),
    ],
)
def test_limits_pass(overrides, kwargs):
    assert gates(make_facts(**overrides), **kwargs) == []


def test_multiple_gates_accumulate_in_enum_order():
    facts = make_facts(
        title="Capa para Galaxy S24",
        available=False,
        price=Decimal("29.90"),
        international=True,
        shipping_cost=None,
    )
    found = gates(facts, category_rules=rules("smartphones", accessory_blocklist=["capa"]))
    assert found == [
        Reason.UNAVAILABLE,
        Reason.ACCESSORY,
        Reason.BELOW_SANE_PRICE,
        Reason.SHIPPING_UNKNOWN_INTERNATIONAL,
    ]
    assert found == sorted(found, key=list(Reason).index)


@pytest.mark.parametrize(
    ("title", "is_accessory"),
    [
        ("SSD 1TB alta capacidade", False),
        ("Gabinete showcase vidro temperado", False),
        ("Capa para Galaxy S24", True),
        ("PELÍCULA de vidro 3D", True),
        ("Kit capa + película", True),
        ("Smartphone (capa)", True),
    ],
)
def test_accessory_word_boundary(title, is_accessory):
    category_rules = rules("smartphones", accessory_blocklist=["capa", "case"])
    found = gates(make_facts(title=title), category_rules=category_rules)
    assert (Reason.ACCESSORY in found) is is_accessory


def test_multiword_accessory_term():
    category_rules = rules("processadores", accessory_blocklist=["pasta térmica"])
    assert gates(make_facts(title="Pasta Termica Arctic MX-4"), category_rules=category_rules) == [
        Reason.ACCESSORY
    ]


def test_domestic_unknown_shipping_is_not_a_gate():
    assert gates(make_facts(shipping_cost=None, international=False)) == []


@pytest.mark.parametrize("app_env", ["local", "test", "staging"])
def test_mock_ok_outside_production(app_env):
    assert gates(make_facts(data_origin="mock", source="mock"), app_env=app_env) == []


def test_official_store_skips_reputation_gate():
    facts = make_facts(seller_official=True, seller_reputation=Decimal("10"))
    assert gates(facts) == []


def test_reason_codes_are_stable():
    assert {r.value for r in GATE_REASONS} == {
        "unavailable",
        "stale_price",
        "mock_in_production",
        "out_of_scope_category",
        "accessory",
        "below_sane_price",
        "low_seller_reputation",
        "coupon_expired",
        "shipping_unknown_international",
    }
    assert {r.value for r in Reason} - {r.value for r in GATE_REASONS} == {
        "low_score",
        "low_confidence",
        "insufficient_history",
        "score_below_auto",
        "suspicious_discount",
        "above_peer_median",
        "insufficient_history_days",
        "unknown_seller",
        "missing_sane_price",
        "superseded",
    }


@pytest.mark.parametrize(
    ("price", "peers", "history", "expected"),
    [
        pytest.param("390.00", (), "1000.00", [Reason.SUSPICIOUS_DISCOUNT], id="61pct-off"),
        pytest.param("400.00", (), "1000.00", [], id="60pct-limit"),
        pytest.param("390.00", (), "1000.00/0.70", [], id="override-0.70"),
        pytest.param("410.00", (), "1000.00", [], id="59pct-off"),
        pytest.param("390.00", ("1000.00",), None, [Reason.SUSPICIOUS_DISCOUNT], id="peers"),
        pytest.param("400.00", ("1000.00",), None, [], id="peers-limit"),
        pytest.param("1001.00", ("1000.00",), None, [Reason.ABOVE_PEER_MEDIAN], id="above"),
        pytest.param("1000.00", ("900.00", "1100.00"), None, [], id="at-median"),
        pytest.param("500.00", (), None, [], id="no-references"),
    ],
)
def test_approval_blockers(price, peers, history, expected):
    from app.curation.gates import check_approval_blockers
    from tests.curation.factories import rich_stats

    category = {}
    if history and "/" in history:
        history, pct = history.split("/")
        category = {"scoring": {"max_auto_discount_pct": pct}}
    stats = (
        rich_stats(median_30d=Decimal(history), median_90d=Decimal(history))
        if history
        else rich_stats(median_30d=None, median_90d=None)
    )
    facts = make_facts(
        price=Decimal(price),
        comparable_price=Decimal(price),
        product_id=7 if peers else None,
        peer_prices=tuple(Decimal(p) for p in peers),
        history=stats,
    )
    assert check_approval_blockers(facts, rules(**category), CFG) == expected


@pytest.mark.parametrize(
    ("title", "is_accessory"),
    [
        ("Kit 3 Películas Galaxy S24", True),
        ("Capas para iPhone 15", True),
        ("Suportes RTX", True),
        ("Cabos PCIe 8 pinos", True),
        ("Cases para SSD", True),
        ("Cartões de memória 128GB", True),
        ("Pastas térmicas Arctic", True),
        ("SSD 1TB alta capacidade", False),
        ("Capacete gamer", False),
        ("Cabeamento estruturado", False),
    ],
)
def test_accessory_plural_forms(title, is_accessory):
    category_rules = rules(
        "smartphones",
        accessory_blocklist=["capa", "suporte", "cabo", "case", "cartão", "pasta térmica"],
    )
    found = gates(make_facts(title=title), category_rules=category_rules)
    assert (Reason.ACCESSORY in found) is is_accessory
