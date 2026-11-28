"""Config de scoring (config/scoring.yaml): carga, validação e override por categoria."""

from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from app.curation.config import (
    COMPONENTS,
    DEFAULT_SCORING_PATH,
    ScoringConfigError,
    load_scoring_config,
)

DESIGN_WEIGHTS = {
    "discount_vs_median": 30,
    "historical_low": 20,
    "cross_listing": 15,
    "seller": 10,
    "rating": 10,
    "category_relevance": 10,
    "shipping": 5,
}


def _write(tmp_path: Path, mutate) -> Path:
    data = yaml.safe_load(DEFAULT_SCORING_PATH.read_text(encoding="utf-8"))
    mutate(data)
    path = tmp_path / "scoring.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return path


def test_default_file_loads():
    cfg = load_scoring_config()
    assert cfg.version
    assert cfg.weights == DESIGN_WEIGHTS
    assert tuple(cfg.weights) == COMPONENTS
    assert sum(cfg.weights.values()) == 100
    t = cfg.thresholds
    assert (t.auto_min_score, t.auto_min_confidence, t.review_min_score) == (
        80,
        Decimal("0.70"),
        60,
    )
    assert t.auto_min_history_snapshots >= 1


def test_weights_must_sum_100(tmp_path):
    path = _write(tmp_path, lambda d: d["weights"].update(shipping=6))
    with pytest.raises(ScoringConfigError, match="100"):
        load_scoring_config(path)


def test_missing_component_weight_rejected(tmp_path):
    path = _write(tmp_path, lambda d: d["weights"].pop("shipping"))
    with pytest.raises(ScoringConfigError, match="shipping"):
        load_scoring_config(path)


def test_unknown_key_rejected(tmp_path):
    path = _write(tmp_path, lambda d: d["thresholds"].update(auto_min_scor=70))
    with pytest.raises(ScoringConfigError, match="auto_min_scor"):
        load_scoring_config(path)


def test_float_rejected(tmp_path):
    path = _write(tmp_path, lambda d: d["thresholds"].update(auto_min_confidence=0.7))
    with pytest.raises(ScoringConfigError, match="float"):
        load_scoring_config(path)


@pytest.mark.parametrize("version", ["", "x" * 33])
def test_version_required_and_max_32(tmp_path, version):
    path = _write(tmp_path, lambda d: d.update(version=version))
    with pytest.raises(ScoringConfigError, match="version"):
        load_scoring_config(path)


def test_missing_file_is_config_error(tmp_path):
    with pytest.raises(ScoringConfigError, match="não encontrado"):
        load_scoring_config(tmp_path / "nope.yaml")


def test_category_override_precedence(tmp_path):
    path = _write(
        tmp_path,
        lambda d: d["categories"].update({"placas-de-video": {"relevance": "0.9"}}),
    )
    cfg = load_scoring_config(path)
    assert cfg.for_category("placas-de-video", {}).relevance == Decimal("0.9")
    db_override = {"scoring": {"relevance": "0.4"}}
    assert cfg.for_category("placas-de-video", db_override).relevance == Decimal("0.4")
    default = cfg.components.category_relevance.default
    assert cfg.for_category("outra", {}).relevance == default
    assert cfg.for_category(None, None).relevance == default


def test_category_weights_override_revalidated():
    cfg = load_scoring_config()
    rules = cfg.for_category(
        "x", {"scoring": {"weights": {"discount_vs_median": 35, "shipping": 0}}}
    )
    assert rules.weights["discount_vs_median"] == 35 and rules.weights["shipping"] == 0
    assert sum(rules.weights.values()) == 100
    with pytest.raises(ScoringConfigError, match="100"):
        cfg.for_category("x", {"scoring": {"weights": {"shipping": 9}}})
    with pytest.raises(ScoringConfigError):
        cfg.for_category("x", {"scoring": {"relevance": "1.5"}})


def test_accessory_terms_union_and_normalized():
    cfg = load_scoring_config()
    rules = cfg.for_category("smartphones", {"accessory_blocklist": ["Capa", "Película"]})
    assert "capa" in rules.accessory_terms
    assert "pelicula" in rules.accessory_terms
    for term in cfg.gates.accessory_blocklist:
        from app.curation.config import normalize_text

        assert normalize_text(term) in rules.accessory_terms


def test_accessory_ignore_global():
    cfg = load_scoring_config()
    rules = cfg.for_category(
        "gabinetes", {"accessory_blocklist": ["filtro"], "accessory_ignore_global": True}
    )
    assert rules.accessory_terms == ("filtro",)


def test_min_sane_price_from_category_config_or_default():
    cfg = load_scoring_config()
    assert cfg.for_category("x", {"min_sane_price": "400.00"}).min_sane_price == Decimal("400.00")
    assert cfg.for_category("x", {}).min_sane_price == cfg.gates.default_min_sane_price


def test_settings_scoring_path_default(base_env):
    from app.core.config import Settings

    assert Settings().scoring_config_path == DEFAULT_SCORING_PATH


def test_settings_scoring_path_env(base_env, tmp_path):
    from app.core.config import Settings

    base_env.setenv("SCORING_CONFIG_PATH", str(tmp_path / "s.yaml"))
    assert Settings().scoring_config_path == tmp_path / "s.yaml"


@pytest.mark.parametrize("value", ["0", "0.00", "-1", 0])
def test_min_sane_price_must_be_positive(value):
    cfg = load_scoring_config()
    with pytest.raises(ScoringConfigError, match="min_sane_price"):
        cfg.for_category("x", {"min_sane_price": value})


def test_has_sane_price_flag():
    cfg = load_scoring_config()
    assert cfg.for_category("x", {"min_sane_price": "10"}).has_sane_price is True
    assert cfg.for_category("x", {}).has_sane_price is False


@pytest.mark.parametrize("value", ["capa", [1, "capa"], {"capa": True}])
def test_accessory_blocklist_must_be_list_of_strings(value):
    cfg = load_scoring_config()
    with pytest.raises(ScoringConfigError, match="accessory_blocklist"):
        cfg.for_category("x", {"accessory_blocklist": value})
