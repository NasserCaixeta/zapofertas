"""API interna: health check (e, nas próximas fases, admin e webhooks)."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from app.core import db as _db
from app.core import redis as _redis
from app.core.config import get_settings
from app.core.logging import bind_correlation_id, configure_logging

CORRELATION_HEADER = "X-Correlation-ID"

log = structlog.get_logger(__name__)


def check_db() -> bool:
    return _db.check_db()


def check_redis() -> bool:
    return _redis.check_redis()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_level)
    log.info("api_startup", app_env=settings.app_env, dry_run=settings.dry_run)
    yield


app = FastAPI(title="ZapOfertas", lifespan=lifespan, docs_url=None, redoc_url=None)


@app.middleware("http")
async def correlation_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    cid = bind_correlation_id(request.headers.get(CORRELATION_HEADER) or None)
    try:
        response = await call_next(request)
    except Exception:
        log.error("unhandled_exception", path=request.url.path, exc_info=True)
        response = JSONResponse(
            status_code=500, content={"error": "internal_error", "correlation_id": cid}
        )
    response.headers[CORRELATION_HEADER] = cid
    return response


@app.get("/health")
def health() -> JSONResponse:
    db_ok = check_db()
    redis_ok = check_redis()
    ok = db_ok and redis_ok
    return JSONResponse(
        status_code=200 if ok else 503,
        content={"status": "ok" if ok else "degraded", "db": db_ok, "redis": redis_ok},
    )
