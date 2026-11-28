"""Tasks Celery (finas: montam dependências e chamam serviços).

Usam `shared_task`, então importar estes módulos não exige configuração; o worker os
inclui via `include` em `app.worker`.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from redis import Redis

from app.connectors.base import MarketplaceConnector
from app.core.config import Settings
from app.curation.service import CurationContext
from app.pricing.final_price import PricingConfig


@dataclass(frozen=True)
class TaskDeps:
    settings: Settings
    session_factory: Callable[[], Any]
    registry: Mapping[str, MarketplaceConnector]
    redis: Redis
    pricing: PricingConfig | None
    curation: CurationContext | None = None


@lru_cache
def deps() -> TaskDeps:
    from app.connectors.registry import build_registry
    from app.core.config import get_settings
    from app.core.db import get_sessionmaker
    from app.core.redis import get_redis
    from app.curation.config import load_scoring_config

    settings = get_settings()
    return TaskDeps(
        settings=settings,
        session_factory=get_sessionmaker(),
        registry=build_registry(settings),
        redis=get_redis(),
        pricing=PricingConfig.from_settings(settings),
        curation=CurationContext(
            config=load_scoring_config(settings.scoring_config_path), app_env=settings.app_env
        ),
    )
