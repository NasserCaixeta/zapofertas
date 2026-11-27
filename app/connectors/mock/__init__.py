"""Conectores mock dos 4 marketplaces (fixtures no formato nativo de cada API)."""

from app.connectors.mock.aliexpress import AliExpressMock
from app.connectors.mock.amazon import AmazonMock
from app.connectors.mock.mercadolivre import MercadoLivreMock
from app.connectors.mock.shopee import ShopeeMock

__all__ = ["AliExpressMock", "AmazonMock", "MercadoLivreMock", "ShopeeMock"]
