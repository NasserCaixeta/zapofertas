from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.catalog.models import Category, Marketplace
from app.catalog.seed import load_categories, seed
from app.pricing.models import RetentionPolicy

REPO_ROOT = Path(__file__).resolve().parents[2]

YAML = """
categories:
  - slug: perifericos
    name: Periféricos
    config:
      keywords: [periférico]
      min_sane_price: "20.00"
      accessory_blocklist: []
  - slug: mouses
    name: Mouses
    parent: perifericos
    config:
      keywords: [mouse]
      min_sane_price: "30.00"
      accessory_blocklist: [mousepad]
"""


@pytest.fixture
def tmp_categories(tmp_path) -> Path:
    path = tmp_path / "categories.yaml"
    path.write_text(YAML, encoding="utf-8")
    return path


def test_seed_is_idempotent(db_session, tmp_categories):
    first = seed(db_session, tmp_categories)
    second = seed(db_session, tmp_categories)
    assert first.created > 0 and second.created == 0
    assert second.updated == 0
    assert db_session.scalar(select(func.count()).select_from(Marketplace)) == 4
    assert db_session.scalar(select(func.count()).select_from(Category)) == 2


def test_seed_links_parent_and_defaults(db_session, tmp_categories):
    seed(db_session, tmp_categories)
    mouses = db_session.scalars(select(Category).where(Category.slug == "mouses")).one()
    assert mouses.parent is not None and mouses.parent.slug == "perifericos"
    assert mouses.config["accessory_blocklist"] == ["mousepad"]
    codes = set(db_session.scalars(select(Marketplace.code)))
    assert codes == {"shopee", "aliexpress", "amazon", "mercadolivre"}
    assert not any(db_session.scalars(select(Marketplace.enabled)))


def test_seed_retention_policy_defaults(db_session, tmp_categories):
    seed(db_session, tmp_categories)
    rows = db_session.execute(
        select(
            Marketplace.code, RetentionPolicy.raw_payload_days, RetentionPolicy.snapshot_days
        ).join(RetentionPolicy, RetentionPolicy.marketplace_id == Marketplace.id)
    ).all()
    by_code = {code: (raw, snap) for code, raw, snap in rows}
    assert by_code["amazon"] == (7, 1)
    assert by_code["shopee"] == (7, 365)
    assert len(by_code) == 4


def test_seed_does_not_reset_marketplace_enabled(db_session, tmp_categories):
    seed(db_session, tmp_categories)
    shopee = db_session.scalars(select(Marketplace).where(Marketplace.code == "shopee")).one()
    shopee.enabled = True
    db_session.flush()
    seed(db_session, tmp_categories)
    db_session.refresh(shopee)
    assert shopee.enabled is True


def test_seed_updates_changed_config(db_session, tmp_categories):
    seed(db_session, tmp_categories)
    tmp_categories.write_text(YAML.replace("keywords: [mouse]", "keywords: [mouse, gamer]"))
    result = seed(db_session, tmp_categories)
    assert result.created == 0 and result.updated == 1
    mouses = db_session.scalars(select(Category).where(Category.slug == "mouses")).one()
    assert mouses.config["keywords"] == ["mouse", "gamer"]


def test_unknown_parent_fails_fast(tmp_path):
    path = tmp_path / "c.yaml"
    path.write_text("categories:\n  - slug: mouses\n    name: Mouses\n    parent: nao-existe\n")
    with pytest.raises(ValueError, match="nao-existe"):
        load_categories(path)


def test_duplicate_slug_fails_fast(tmp_path):
    path = tmp_path / "c.yaml"
    path.write_text("categories:\n  - {slug: a, name: A}\n  - {slug: a, name: A2}\n")
    with pytest.raises(ValueError, match="a"):
        load_categories(path)


def test_invalid_slug_rejected(tmp_path):
    path = tmp_path / "c.yaml"
    path.write_text("categories:\n  - {slug: Placas_de_Vídeo, name: X}\n")
    with pytest.raises(ValueError):
        load_categories(path)


def test_children_come_after_parents(tmp_path):
    path = tmp_path / "c.yaml"
    path.write_text(
        "categories:\n  - {slug: filho, name: F, parent: pai}\n  - {slug: pai, name: P}\n"
    )
    assert [s.slug for s in load_categories(path)] == ["pai", "filho"]


def test_repo_categories_yaml_is_valid():
    specs = load_categories(REPO_ROOT / "config/categories.yaml")
    assert len(specs) == 19 and len({s.slug for s in specs}) == 19
    for s in specs:
        assert {"keywords", "min_sane_price", "accessory_blocklist"} <= set(s.config)
        assert s.config["keywords"]
    smart = next(s for s in specs if s.slug == "smartphones")
    assert "capa" in smart.config["accessory_blocklist"]


def test_seed_module_configures_all_mappers_in_fresh_interpreter():
    """Regressão: `python -m app.catalog.seed` falhava porque nem todos os modelos
    estavam importados (relationship 'CollectionRun' não resolvia)."""
    import subprocess
    import sys

    code = (
        "import app.catalog.seed\n"
        "from sqlalchemy.orm import configure_mappers\n"
        "configure_mappers()\n"
    )
    proc = subprocess.run(  # noqa: S603 — comando fixo
        [sys.executable, "-c", code], cwd=REPO_ROOT, capture_output=True, text=True, check=False
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
