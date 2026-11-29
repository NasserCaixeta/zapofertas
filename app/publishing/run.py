"""Executa um ciclo síncrono da publicação. A execução periódica fica com o Celery."""

import argparse
import sys
from collections.abc import Callable, Mapping

from pydantic import ValidationError
from redis import Redis
from sqlalchemy.orm import Session

from app.connectors.base import MarketplaceConnector
from app.connectors.registry import build_registry
from app.core.config import Settings, get_settings
from app.core.db import get_sessionmaker
from app.core.models_base import utcnow
from app.core.redis import get_redis
from app.publishing.config import PublishingConfig, PublishingConfigError, load_publishing_config
from app.publishing.dispatcher import dispatch, reap
from app.publishing.killswitch import is_publishing_blocked
from app.publishing.outbox import enqueue
from app.publishing.publishers import PublisherRegistry, build_publisher_registry


def main(
    argv: list[str] | None = None,
    *,
    session_factory: Callable[[], Session] | None = None,
    registry: Mapping[str, MarketplaceConnector] | None = None,
    settings: Settings | None = None,
    cfg: PublishingConfig | None = None,
    redis: Redis | None = None,
    publishers: PublisherRegistry | None = None,
) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.publishing.run", description=__doc__)
    parser.add_argument("--once", action="store_true", required=True)
    parser.parse_args(argv)
    try:
        settings = settings if settings is not None else get_settings()
        cfg = cfg if cfg is not None else load_publishing_config(settings.publishing_config_path)
    except (ValidationError, PublishingConfigError):
        print("Erro na configuração de publicação.", file=sys.stderr)
        return 2

    factory = session_factory if session_factory is not None else get_sessionmaker()
    registry = registry if registry is not None else build_registry(settings)
    redis = redis if redis is not None else get_redis()

    def blocked() -> bool:
        return is_publishing_blocked(settings, redis)

    publishers = (
        publishers
        if publishers is not None
        else build_publisher_registry(settings, is_blocked=blocked)
    )
    recovered = reap(factory, cfg=cfg, now=utcnow())
    queued = enqueue(factory, registry=registry, cfg=cfg, blocked=blocked(), now=utcnow())
    delivered = dispatch(
        factory,
        publishers=publishers,
        cfg=cfg,
        dry_run=settings.dry_run,
        is_blocked=blocked,
        now=utcnow,
    )
    print(
        f"Fila={queued.created} expiradas={queued.expired_deals} erros={queued.errors} "
        f"puladas={dict(queued.skipped)}"
    )
    print(
        f"Envios={delivered.sent} falhas={delivered.failed} retries={delivered.retry} "
        f"incertas={delivered.unknown} recuperadas={recovered} "
        f"puladas={dict(delivered.skipped)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
