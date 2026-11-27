"""Cliente HTTP resiliente por marketplace: timeout, retry, rate limit e circuit breaker.

- Retry (tenacity) em timeout/erro de transporte, 429 e 5xx, com espera exponencial
  aleatória; `Retry-After` é respeitado quando presente. 4xx (≠ 429) não é retentado.
- Rate limit: token bucket em Redis (script Lua atômico), chave `rl:{marketplace}`,
  compartilhado entre processos; sem token em até 5 s → `RateLimited`.
- Circuit breaker: cada falha retentável incrementa `cb:{marketplace}:fails`
  (TTL = cooldown); ao atingir o limiar abre `cb:{marketplace}:open` (TTL = cooldown)
  e as chamadas falham com `CircuitOpen` sem tocar a rede. Sucesso zera o contador.
- Sem proteção SSRF aqui: `base_url` é fixa por conector (SSRF fica no download de
  imagens, fase 6).
"""

import time
from collections.abc import Callable
from typing import Any

import httpx
import structlog
from redis import Redis
from tenacity import (
    RetryCallState,
    Retrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_random_exponential,
)
from tenacity.wait import wait_base

from app.connectors.errors import CircuitOpen, ConnectorError, RateLimited, UpstreamError
from app.core.config import MarketplaceCode

log = structlog.get_logger(__name__)

MAX_RETRY_AFTER_S = 60.0
RATE_LIMIT_MAX_WAIT_S = 5.0

# KEYS[1] = bucket; ARGV = rate/s, burst, now (s). Retorna {permitido, espera_em_s}.
_BUCKET_SCRIPT = """
local rate = tonumber(ARGV[1])
local burst = tonumber(ARGV[2])
local now = tonumber(ARGV[3])
local data = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(data[1])
local ts = tonumber(data[2])
if tokens == nil or ts == nil then
  tokens = burst
  ts = now
end
local elapsed = now - ts
if elapsed < 0 then elapsed = 0 end
tokens = math.min(burst, tokens + elapsed * rate)
local allowed = 0
local wait = 0
if tokens >= 1 then
  tokens = tokens - 1
  allowed = 1
else
  wait = (1 - tokens) / rate
end
redis.call('HSET', KEYS[1], 'tokens', tostring(tokens), 'ts', tostring(now))
redis.call('EXPIRE', KEYS[1], math.ceil(burst / rate) + 60)
return {allowed, tostring(wait)}
"""


class _RetryableFailure(Exception):
    """Falha transitória de uma tentativa (uso interno do loop de retry)."""

    def __init__(self, reason: str, http_status: int | None, retry_after: float | None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.http_status = http_status
        self.retry_after = retry_after


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        return None  # formato HTTP-date não é usado pelas APIs alvo
    return min(max(seconds, 0.0), MAX_RETRY_AFTER_S)


class _WaitRespectingRetryAfter(wait_base):
    def __init__(self, base: wait_base) -> None:
        self.base = base

    def __call__(self, retry_state: RetryCallState) -> float:
        exc = retry_state.outcome.exception() if retry_state.outcome else None
        if isinstance(exc, _RetryableFailure) and exc.retry_after is not None:
            return exc.retry_after
        return self.base(retry_state)


class ResilientClient:
    def __init__(
        self,
        marketplace: MarketplaceCode,
        *,
        redis: Redis,
        base_url: str,
        timeout_s: float = 10.0,
        max_attempts: int = 4,
        rate_per_s: float = 1.0,
        burst: int = 2,
        breaker_threshold: int = 5,
        breaker_cooldown_s: int = 300,
        on_error: Callable[[ConnectorError], None] | None = None,
        wait: wait_base | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.marketplace = marketplace
        self.redis = redis
        self.max_attempts = max_attempts
        self.rate_per_s = rate_per_s
        self.burst = burst
        self.breaker_threshold = breaker_threshold
        self.breaker_cooldown_s = breaker_cooldown_s
        self.on_error = on_error
        self._wait = _WaitRespectingRetryAfter(
            wait or wait_random_exponential(multiplier=1, max=30)
        )
        self._sleep = sleep
        self._clock = clock
        self._http = httpx.Client(base_url=base_url, timeout=timeout_s, transport=transport)
        self._bucket = redis.register_script(_BUCKET_SCRIPT)
        self._rl_key = f"rl:{marketplace}"
        self._fails_key = f"cb:{marketplace}:fails"
        self._open_key = f"cb:{marketplace}:open"

    # -- API pública -------------------------------------------------------------

    def request(self, method: str, path: str, *, operation: str, **kwargs: Any) -> httpx.Response:
        try:
            return self._request(method, path, operation, **kwargs)
        except ConnectorError as err:
            self._notify(err)
            raise

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "ResilientClient":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # -- internos ----------------------------------------------------------------

    def _request(self, method: str, path: str, operation: str, **kwargs: Any) -> httpx.Response:
        retrying = Retrying(
            stop=stop_after_attempt(self.max_attempts),
            wait=self._wait,
            retry=retry_if_exception_type(_RetryableFailure),
            sleep=self._sleep,
            reraise=True,
        )
        try:
            for attempt in retrying:
                with attempt:
                    return self._attempt(method, path, operation, **kwargs)
        except _RetryableFailure as exc:
            raise UpstreamError(
                self.marketplace,
                operation,
                retryable=True,
                http_status=exc.http_status,
                message=f"tentativas esgotadas ({self.max_attempts}): {exc.reason}",
            ) from exc
        raise AssertionError("unreachable")  # pragma: no cover

    def _attempt(self, method: str, path: str, operation: str, **kwargs: Any) -> httpx.Response:
        if self.redis.exists(self._open_key):
            raise CircuitOpen(
                self.marketplace, operation, retryable=True, message="circuito aberto"
            )
        self._acquire_token(operation)
        try:
            response = self._http.request(method, path, **kwargs)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            self._record_failure()
            log.warning(
                "upstream_transport_error",
                marketplace=self.marketplace,
                operation=operation,
                error=type(exc).__name__,
            )
            raise _RetryableFailure(type(exc).__name__, None, None) from exc
        except httpx.HTTPError as exc:
            # TooManyRedirects, DecodingError etc.: problema de protocolo/payload, não de
            # disponibilidade — não retenta e não conta para o breaker.
            raise UpstreamError(
                self.marketplace,
                operation,
                retryable=False,
                message=f"{type(exc).__name__}: {exc}",
            ) from exc

        status = response.status_code
        if status == 429 or status >= 500:
            self._record_failure()
            log.warning(
                "upstream_retryable_status",
                marketplace=self.marketplace,
                operation=operation,
                http_status=status,
            )
            raise _RetryableFailure(
                f"HTTP {status}", status, _parse_retry_after(response.headers.get("Retry-After"))
            )
        if status >= 400:
            raise UpstreamError(
                self.marketplace,
                operation,
                retryable=False,
                http_status=status,
                message=f"HTTP {status}",
            )
        self.redis.delete(self._fails_key)
        return response

    def _acquire_token(self, operation: str) -> None:
        deadline = self._clock() + RATE_LIMIT_MAX_WAIT_S
        while True:
            allowed, wait_s = self._bucket(
                keys=[self._rl_key], args=[self.rate_per_s, self.burst, self._clock()]
            )
            if int(allowed) == 1:
                return
            wait = float(wait_s)
            if self._clock() + wait > deadline:
                raise RateLimited(
                    self.marketplace,
                    operation,
                    retryable=True,
                    message=f"sem token de rate limit em {RATE_LIMIT_MAX_WAIT_S:.0f}s",
                )
            self._sleep(wait)

    def _record_failure(self) -> None:
        # INCR + EXPIRE (NX) atômicos: o contador nunca fica sem TTL.
        pipe = self.redis.pipeline(transaction=True)
        pipe.incr(self._fails_key)
        pipe.expire(self._fails_key, self.breaker_cooldown_s, nx=True)
        fails, _ = pipe.execute()
        if fails >= self.breaker_threshold:
            self.redis.set(self._open_key, 1, ex=self.breaker_cooldown_s)
            self.redis.delete(self._fails_key)
            log.error(
                "circuit_opened",
                marketplace=self.marketplace,
                cooldown_s=self.breaker_cooldown_s,
            )

    def _notify(self, err: ConnectorError) -> None:
        if self.on_error is None:
            return
        try:
            self.on_error(err)
        except Exception:
            log.exception("on_error_hook_failed", marketplace=self.marketplace)
