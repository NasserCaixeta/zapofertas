"""Erros de integração com marketplaces (gravados como `IntegrationError` na fase 3)."""

from app.core.config import MarketplaceCode


class ConnectorError(Exception):
    def __init__(
        self,
        marketplace: MarketplaceCode,
        operation: str,
        retryable: bool,
        http_status: int | None = None,
        message: str = "",
    ) -> None:
        self.marketplace = marketplace
        self.operation = operation
        self.retryable = retryable
        self.http_status = http_status
        self.message = message or type(self).__name__
        super().__init__(f"[{marketplace}:{operation}] {self.message}")


class RateLimited(ConnectorError):
    """Sem token no rate limiter local dentro do tempo máximo de espera."""


class CircuitOpen(ConnectorError):
    """Circuit breaker do marketplace aberto: nenhuma chamada de rede é feita."""


class UpstreamError(ConnectorError):
    """Falha do marketplace: 4xx (não retentável) ou 5xx/429/timeout após esgotar tentativas."""
