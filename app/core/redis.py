"""Cliente Redis compartilhado."""

from functools import lru_cache

import redis

from app.core.config import get_settings

CHECK_TIMEOUT_S = 2


@lru_cache
def get_redis() -> redis.Redis:
    return redis.Redis.from_url(
        str(get_settings().redis_url),
        socket_timeout=CHECK_TIMEOUT_S,
        socket_connect_timeout=CHECK_TIMEOUT_S,
    )


def check_redis() -> bool:
    """`PING` com timeout de 2 s. Nunca levanta."""
    try:
        return bool(get_redis().ping())
    except Exception:  # health check reporta, não propaga
        return False
