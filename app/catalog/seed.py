"""Seed idempotente de marketplaces, políticas de retenção e categorias.

Uso: `uv run python -m app.catalog.seed [caminho/categories.yaml]`.

Regras de upsert:
- categorias: por `slug`; o YAML é a fonte da verdade (nome, pai, ativo, config);
- marketplaces: por `code`; o nome é atualizado, `enabled` nunca é sobrescrito
  (é estado operacional);
- retenção: criada se ausente; valores existentes não são tocados (editáveis por SQL).
"""

import re
import sys
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

import app.models  # noqa: F401 — registra todos os mappers (relationships por nome)
from app.catalog.models import Category, Marketplace
from app.pricing.models import RetentionPolicy

DEFAULT_CATEGORIES_PATH = Path(__file__).resolve().parents[2] / "config" / "categories.yaml"

MARKETPLACES: dict[str, str] = {
    "shopee": "Shopee",
    "aliexpress": "AliExpress",
    "amazon": "Amazon",
    "mercadolivre": "Mercado Livre",
}
DEFAULT_RETENTION = {"raw_payload_days": 7, "snapshot_days": 365}
# Hipótese do design §7 (preço exibível da Amazon por no máximo 1 dia) até ler os termos.
RETENTION_OVERRIDES: dict[str, dict[str, int]] = {"amazon": {"snapshot_days": 1}}

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class CategorySpec(BaseModel):
    slug: str
    name: str
    parent: str | None = None
    active: bool = True
    config: dict[str, Any] = Field(default_factory=dict)

    @field_validator("slug", "parent")
    @classmethod
    def _kebab_ascii(cls, value: str | None) -> str | None:
        if value is not None and not _SLUG_RE.match(value):
            raise ValueError(f"slug inválido (use kebab-case ASCII): {value!r}")
        return value

    @field_validator("config")
    @classmethod
    def _sane_price_is_decimal(cls, value: dict[str, Any]) -> dict[str, Any]:
        price = value.get("min_sane_price")
        if price is not None:
            if isinstance(price, float):
                raise ValueError("min_sane_price deve ser string ou inteiro, nunca float")
            try:
                amount = Decimal(str(price))
            except InvalidOperation as exc:
                raise ValueError(f"min_sane_price inválido: {price!r}") from exc
            if not amount > 0:
                raise ValueError(f"min_sane_price deve ser > 0: {price!r}")
        blocklist = value.get("accessory_blocklist")
        if blocklist is not None and (
            not isinstance(blocklist, list)
            or not all(isinstance(t, str) and t.strip() for t in blocklist)
        ):
            raise ValueError("accessory_blocklist deve ser uma lista de strings não vazias")
        return value


@dataclass(frozen=True)
class SeedResult:
    created: int
    updated: int


def load_categories(path: Path) -> list[CategorySpec]:
    """Lê e valida o YAML. Devolve as categorias com pais antes dos filhos."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    specs = [CategorySpec.model_validate(item) for item in data.get("categories", [])]

    by_slug: dict[str, CategorySpec] = {}
    for spec in specs:
        if spec.slug in by_slug:
            raise ValueError(f"slug de categoria duplicado: {spec.slug!r}")
        by_slug[spec.slug] = spec
    for spec in specs:
        if spec.parent is not None and spec.parent not in by_slug:
            raise ValueError(f"categoria {spec.slug!r} referencia pai inexistente: {spec.parent!r}")

    ordered: list[CategorySpec] = []
    visiting: set[str] = set()
    done: set[str] = set()

    def visit(spec: CategorySpec) -> None:
        if spec.slug in done:
            return
        if spec.slug in visiting:
            raise ValueError(f"ciclo na hierarquia de categorias em {spec.slug!r}")
        visiting.add(spec.slug)
        if spec.parent is not None:
            visit(by_slug[spec.parent])
        visiting.discard(spec.slug)
        done.add(spec.slug)
        ordered.append(spec)

    for spec in specs:
        visit(spec)
    return ordered


def seed(session: Session, categories_path: Path) -> SeedResult:
    """Upsert idempotente. Faz `flush`, não `commit` (o chamador controla a transação)."""
    specs = load_categories(categories_path)
    created = updated = 0

    marketplaces = {m.code: m for m in session.scalars(select(Marketplace))}
    for code, name in MARKETPLACES.items():
        mkt = marketplaces.get(code)
        if mkt is None:
            mkt = Marketplace(code=code, name=name, enabled=False)
            session.add(mkt)
            marketplaces[code] = mkt
            created += 1
        elif mkt.name != name:
            mkt.name = name
            updated += 1
    session.flush()

    existing_policies = set(session.scalars(select(RetentionPolicy.marketplace_id)))
    for code, mkt in marketplaces.items():
        if code in MARKETPLACES and mkt.id not in existing_policies:
            values = {**DEFAULT_RETENTION, **RETENTION_OVERRIDES.get(code, {})}
            session.add(RetentionPolicy(marketplace_id=mkt.id, **values))
            created += 1

    categories = {c.slug: c for c in session.scalars(select(Category))}
    for spec in specs:
        parent_id = categories[spec.parent].id if spec.parent else None
        cat = categories.get(spec.slug)
        if cat is None:
            cat = Category(
                slug=spec.slug,
                name=spec.name,
                parent_id=parent_id,
                active=spec.active,
                config=spec.config,
            )
            session.add(cat)
            categories[spec.slug] = cat
            created += 1
        else:
            changed = False
            for attr, value in (
                ("name", spec.name),
                ("parent_id", parent_id),
                ("active", spec.active),
                ("config", spec.config),
            ):
                if getattr(cat, attr) != value:
                    setattr(cat, attr, value)
                    changed = True
            updated += int(changed)
        session.flush()  # garante o id do pai antes dos filhos

    return SeedResult(created=created, updated=updated)


def main(argv: list[str] | None = None) -> int:
    from app.core.db import get_sessionmaker

    args = sys.argv[1:] if argv is None else argv
    path = Path(args[0]) if args else DEFAULT_CATEGORIES_PATH
    with get_sessionmaker()() as session, session.begin():
        result = seed(session, path)
    print(f"seed concluído: {result.created} criados, {result.updated} atualizados")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
