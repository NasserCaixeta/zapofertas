"""Validação do config de categoria no seed (sem banco)."""

import pytest
from pydantic import ValidationError

from app.catalog.seed import CategorySpec


@pytest.mark.parametrize("value", ["0", "-5", 0])
def test_min_sane_price_must_be_positive(value):
    with pytest.raises(ValidationError, match="min_sane_price"):
        CategorySpec(slug="x", name="x", config={"min_sane_price": value})


@pytest.mark.parametrize("value", ["capa", [1], [""]])
def test_accessory_blocklist_must_be_list_of_strings(value):
    with pytest.raises(ValidationError, match="accessory_blocklist"):
        CategorySpec(slug="x", name="x", config={"accessory_blocklist": value})


def test_valid_config_accepted():
    spec = CategorySpec(
        slug="x", name="x", config={"min_sane_price": "10.00", "accessory_blocklist": ["capa"]}
    )
    assert spec.config["accessory_blocklist"] == ["capa"]
