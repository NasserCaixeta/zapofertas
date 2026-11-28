"""Lock distribuído simples em Redis (`SET NX EX` + liberação só pelo dono)."""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import structlog
from redis import Redis

log = structlog.get_logger(__name__)

# Apaga a chave só se o valor ainda for o token de quem adquiriu (evita liberar o
# lock de outro processo depois que o TTL do nosso expirou).
_RELEASE_SCRIPT = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
  return redis.call('DEL', KEYS[1])
end
return 0
"""


@contextmanager
def redis_lock(redis: Redis, key: str, ttl_s: int) -> Iterator[bool]:
    """Tenta adquirir sem esperar; entrega `True` se adquiriu, `False` se ocupado."""
    token = uuid.uuid4().hex
    acquired = bool(redis.set(key, token, nx=True, ex=ttl_s))
    try:
        yield acquired
    finally:
        if acquired:
            try:
                redis.eval(_RELEASE_SCRIPT, 1, key, token)
            except Exception:  # não mascara o resultado/exceção do bloco; o TTL libera
                log.warning("lock_release_failed", key=key, exc_info=True)
