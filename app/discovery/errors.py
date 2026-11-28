"""Gravação de `IntegrationError` (falhas de conector e de normalização).

`connector_error_hook` é a função estável que os conectores reais (fase 7) passam como
`on_error` do `ResilientClient`: ela grava o erro no run corrente, definido pelo serviço
de discovery via `current_error_hook`. Erros gravados pelo hook são marcados para não
serem gravados de novo quando a mesma exceção sobe até o serviço.
"""

from collections.abc import Callable
from contextlib import suppress
from contextvars import ContextVar
from typing import Any

import structlog
from sqlalchemy.orm import Session

from app.connectors.errors import ConnectorError
from app.discovery.models import IntegrationError

log = structlog.get_logger(__name__)

RECORDED_ATTR = "_zapofertas_recorded"
MAX_MESSAGE_LEN = 2000


def is_recorded(exc: BaseException) -> bool:
    return bool(getattr(exc, RECORDED_ATTR, False))


def record_integration_error(
    session: Session,
    *,
    marketplace_id: int,
    collection_run_id: int | None,
    exc: BaseException,
    operation: str,
    context: dict[str, Any] | None = None,
) -> IntegrationError:
    """Adiciona o erro à sessão (flush; o chamador commita) e marca a exceção."""
    if isinstance(exc, ConnectorError):
        operation, http_status, retryable = exc.operation, exc.http_status, exc.retryable
        message = exc.message
    else:
        http_status, retryable, message = None, False, str(exc) or type(exc).__name__
    row = IntegrationError(
        marketplace_id=marketplace_id,
        collection_run_id=collection_run_id,
        operation=operation[:64],
        error_type=type(exc).__name__[:64],
        message=message[:MAX_MESSAGE_LEN],
        http_status=http_status,
        retryable=retryable,
        context=context or {},
    )
    session.add(row)
    session.flush()
    with suppress(AttributeError):  # exceções com __slots__ não aceitam o marcador
        setattr(exc, RECORDED_ATTR, True)
    log.warning(
        "integration_error",
        operation=operation,
        error_type=row.error_type,
        http_status=http_status,
        retryable=retryable,
        collection_run_id=collection_run_id,
    )
    return row


class ErrorRecorder:
    """Hook `on_error`: grava cada `ConnectorError` em sessão própria e conta os erros."""

    def __init__(
        self,
        session_factory: Callable[[], Session],
        marketplace_id: int,
        run_id: int | None,
        context: dict[str, Any] | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.marketplace_id = marketplace_id
        self.run_id = run_id
        self.context = context or {}
        self.count = 0

    def __call__(self, err: ConnectorError) -> None:
        """Conta só o que gravou: se falhar, o serviço grava/conta a exceção quando ela subir."""
        try:
            with self.session_factory() as session:
                record_integration_error(
                    session,
                    marketplace_id=self.marketplace_id,
                    collection_run_id=self.run_id,
                    exc=err,
                    operation=err.operation,
                    context=self.context,
                )
                session.commit()
            self.count += 1
        except Exception:  # nunca propaga ao conector; o erro original segue seu curso
            with suppress(AttributeError):
                setattr(err, RECORDED_ATTR, False)
            log.exception(
                "integration_error_not_recorded",
                operation=err.operation,
                run_id=self.run_id,
                marketplace=err.marketplace,
            )


def make_error_hook(
    session_factory: Callable[[], Session],
    marketplace_id: int,
    run_id: int | None,
    context: dict[str, Any] | None = None,
) -> ErrorRecorder:
    return ErrorRecorder(session_factory, marketplace_id, run_id, context)


current_error_hook: ContextVar[ErrorRecorder | None] = ContextVar(
    "current_error_hook", default=None
)


def connector_error_hook(err: ConnectorError) -> None:
    """`on_error` estável para conectores: delega ao hook do run corrente (se houver)."""
    hook = current_error_hook.get()
    if hook is None:
        log.warning("connector_error_without_run", marketplace=err.marketplace, error=str(err))
        return
    hook(err)
