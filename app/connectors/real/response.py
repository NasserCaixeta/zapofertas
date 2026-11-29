"""Limites de confiança para HTTP e envelopes retornados pelos provedores."""

import json
from decimal import Decimal
from typing import Any

import httpx

from app.connectors.errors import UpstreamError
from app.core.config import MarketplaceCode
from app.discovery.errors import connector_error_hook


def unexpected(
    marketplace: MarketplaceCode, operation: str, message: str, *, retryable: bool = False
) -> UpstreamError:
    error = UpstreamError(marketplace, operation, retryable=retryable, message=message)
    connector_error_hook(error)
    return error


def json_object(
    response: httpx.Response, marketplace: MarketplaceCode, operation: str
) -> dict[str, Any]:
    if not response.is_success:
        raise unexpected(marketplace, operation, f"status inesperado: {response.status_code}")
    try:
        payload = response.json(parse_float=Decimal)
    except ValueError:
        raise unexpected(marketplace, operation, "resposta da API não é JSON válido") from None
    if not isinstance(payload, dict):
        raise unexpected(marketplace, operation, "resposta da API deve ser um objeto JSON")
    return payload


def string_literal(value: str) -> str:
    """Cadeia JSON compatível com a gramática de literais GraphQL."""
    return json.dumps(value, ensure_ascii=False)
