"""Consulta uma pequena amostra da API real para validar o schema antes do shadow."""

import argparse
import json
import sys
from collections.abc import Mapping, Sequence

from redis import RedisError

from app.catalog.seed import DEFAULT_CATEGORIES_PATH, CategorySpec, load_categories
from app.connectors.base import MarketplaceConnector
from app.connectors.errors import ConnectorError
from app.connectors.registry import build_registry
from app.core.config import get_settings


def main(
    argv: list[str] | None = None,
    *,
    registry: Mapping[str, MarketplaceConnector] | None = None,
    categories: Sequence[CategorySpec] | None = None,
) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.connectors.validate", description=__doc__)
    parser.add_argument("marketplace", choices=("shopee", "aliexpress"))
    parser.add_argument("category", metavar="CATEGORIA")
    parser.add_argument("--limit", type=int, default=3, choices=range(1, 11), metavar="1-10")
    parser.add_argument("--item", metavar="ID", help="consulta adicional de um item específico")
    args = parser.parse_args(argv)

    try:
        category_specs = (
            load_categories(DEFAULT_CATEGORIES_PATH) if categories is None else categories
        )
        connectors = build_registry(get_settings()) if registry is None else registry
    except (ValueError, OSError):
        print("Configuração de conectores ou categorias inválida.", file=sys.stderr)
        return 2

    connector = connectors.get(args.marketplace)
    if connector is None or connector.data_origin != "real":
        print("Habilite o conector real com a flag e as credenciais do provedor.", file=sys.stderr)
        return 2
    category = next((c for c in category_specs if c.active and c.slug == args.category), None)
    if category is None:
        print("Categoria desconhecida ou inativa.", file=sys.stderr)
        return 2

    try:
        sample = connector.discover(category, args.limit)
        found = connector.get_item(args.item) is not None if args.item is not None else None
    except ConnectorError as exc:
        print(f"Falha na API durante {exc.operation}.", file=sys.stderr)
        return 1
    except RedisError:
        print("Redis indisponível para limitar as consultas.", file=sys.stderr)
        return 1

    print(
        json.dumps(
            {
                "marketplace": args.marketplace,
                "categoria": category.slug,
                "amostra": len(sample),
                "moedas": sorted({item.currency for item in sample}),
                "estoque_confirmado": sum(item.available for item in sample),
                "item_encontrado": found,
            },
            ensure_ascii=False,
        )
    )
    return 0 if sample and found is not False else 1


if __name__ == "__main__":
    raise SystemExit(main())
