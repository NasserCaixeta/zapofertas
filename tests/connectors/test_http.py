import fakeredis
import httpx
import pytest
from tenacity import wait_none

from app.connectors.errors import CircuitOpen, ConnectorError, RateLimited, UpstreamError
from app.connectors.http import ResilientClient

BASE = "https://api.test"


class FakeClock:
    """Relógio controlado: `sleep` avança o tempo em vez de dormir."""

    def __init__(self) -> None:
        self.now = 1_000_000.0
        self.sleeps: list[float] = []

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def redis():
    return fakeredis.FakeRedis()


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def errors():
    return []


def make_client(redis, clock, errors, marketplace="shopee", **overrides):
    params = {
        "redis": redis,
        "base_url": BASE,
        "rate_per_s": 1000.0,
        "burst": 1000,
        "wait": wait_none(),
        "sleep": clock.sleep,
        "clock": clock.time,
        "on_error": errors.append,
        **overrides,
    }
    return ResilientClient(marketplace, **params)


@pytest.fixture
def client(redis, clock, errors):
    c = make_client(redis, clock, errors)
    yield c
    c.close()


def test_retries_5xx_then_succeeds(client, respx_mock):
    route = respx_mock.get("https://api.test/x").mock(
        side_effect=[httpx.Response(503), httpx.Response(200)]
    )
    assert client.request("GET", "/x", operation="t").status_code == 200 and route.call_count == 2


def test_retries_timeout_and_transport_errors(client, respx_mock):
    route = respx_mock.get("https://api.test/x").mock(
        side_effect=[httpx.ReadTimeout("t"), httpx.ConnectError("c"), httpx.Response(200)]
    )
    assert client.request("GET", "/x", operation="t").status_code == 200
    assert route.call_count == 3


def test_4xx_not_retried(client, respx_mock, errors):
    route = respx_mock.get("https://api.test/x").mock(return_value=httpx.Response(400))
    with pytest.raises(UpstreamError) as exc:
        client.request("GET", "/x", operation="search")
    assert exc.value.retryable is False and exc.value.http_status == 400
    assert exc.value.marketplace == "shopee" and exc.value.operation == "search"
    assert route.call_count == 1


def test_4xx_does_not_count_for_breaker(redis, clock, errors, respx_mock):
    c = make_client(redis, clock, errors, max_attempts=1, breaker_threshold=2)
    respx_mock.get("https://api.test/x").mock(return_value=httpx.Response(404))
    for _ in range(3):
        with pytest.raises(UpstreamError):
            c.request("GET", "/x", operation="t")
    assert not redis.exists("cb:shopee:open")


def test_gives_up_after_max_attempts(client, respx_mock):
    route = respx_mock.get("https://api.test/x").mock(return_value=httpx.Response(503))
    with pytest.raises(UpstreamError) as exc:
        client.request("GET", "/x", operation="t")
    assert exc.value.retryable is True and exc.value.http_status == 503
    assert route.call_count == 4


def test_429_respects_retry_after(redis, clock, errors, respx_mock):
    c = make_client(redis, clock, errors)
    respx_mock.get("https://api.test/x").mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "3"}), httpx.Response(200)]
    )
    assert c.request("GET", "/x", operation="t").status_code == 200
    assert clock.sleeps == [3.0]


def test_breaker_opens_and_short_circuits(redis, clock, errors, respx_mock):
    c = make_client(redis, clock, errors, max_attempts=1, breaker_threshold=5)
    route = respx_mock.get("https://api.test/x").mock(return_value=httpx.Response(500))
    for _ in range(5):
        with pytest.raises(UpstreamError):
            c.request("GET", "/x", operation="t")
    with pytest.raises(CircuitOpen):
        c.request("GET", "/x", operation="t")
    assert route.call_count == 5
    assert 0 < redis.ttl("cb:shopee:open") <= 300


def test_breaker_opening_mid_retry_stops_retrying(redis, clock, errors, respx_mock):
    c = make_client(redis, clock, errors, max_attempts=4, breaker_threshold=2)
    route = respx_mock.get("https://api.test/x").mock(return_value=httpx.Response(502))
    with pytest.raises(CircuitOpen):
        c.request("GET", "/x", operation="t")
    assert route.call_count == 2


def test_success_resets_failure_counter(redis, clock, errors, respx_mock):
    c = make_client(redis, clock, errors, max_attempts=1, breaker_threshold=3)
    respx_mock.get("https://api.test/x").mock(
        side_effect=[httpx.Response(500), httpx.Response(500), httpx.Response(200)]
        + [httpx.Response(500)] * 2
    )
    for _ in range(2):
        with pytest.raises(UpstreamError):
            c.request("GET", "/x", operation="t")
    c.request("GET", "/x", operation="t")
    assert not redis.exists("cb:shopee:fails")
    for _ in range(2):
        with pytest.raises(UpstreamError):
            c.request("GET", "/x", operation="t")
    assert not redis.exists("cb:shopee:open")


def test_breaker_is_per_marketplace(redis, clock, errors, respx_mock):
    redis.set("cb:shopee:open", 1, ex=300)
    shopee = make_client(redis, clock, errors, marketplace="shopee")
    aliexpress = make_client(redis, clock, errors, marketplace="aliexpress")
    route = respx_mock.get("https://api.test/x").mock(return_value=httpx.Response(200))
    with pytest.raises(CircuitOpen):
        shopee.request("GET", "/x", operation="t")
    assert aliexpress.request("GET", "/x", operation="t").status_code == 200
    assert route.call_count == 1


def test_on_error_hook_called(client, respx_mock, errors):
    respx_mock.get("https://api.test/x").mock(return_value=httpx.Response(400))
    with pytest.raises(UpstreamError):
        client.request("GET", "/x", operation="get_item")
    assert len(errors) == 1 and isinstance(errors[0], ConnectorError)
    assert errors[0].operation == "get_item" and errors[0].http_status == 400


def test_on_error_hook_failure_does_not_mask_error(redis, clock, respx_mock):
    def bad_hook(_err):
        raise RuntimeError("hook quebrado")

    c = make_client(redis, clock, [], on_error=bad_hook)
    respx_mock.get("https://api.test/x").mock(return_value=httpx.Response(400))
    with pytest.raises(UpstreamError):
        c.request("GET", "/x", operation="t")


def test_rate_limit_waits_for_token(redis, clock, errors, respx_mock):
    c = make_client(redis, clock, errors, rate_per_s=1.0, burst=2)
    respx_mock.get("https://api.test/x").mock(return_value=httpx.Response(200))
    for _ in range(3):
        c.request("GET", "/x", operation="t")
    assert len(clock.sleeps) == 1 and clock.sleeps[0] == pytest.approx(1.0)


def test_rate_limit_gives_up_after_5s(redis, clock, errors, respx_mock):
    c = make_client(redis, clock, errors, rate_per_s=0.1, burst=1)
    route = respx_mock.get("https://api.test/x").mock(return_value=httpx.Response(200))
    c.request("GET", "/x", operation="t")
    with pytest.raises(RateLimited):
        c.request("GET", "/x", operation="t")
    assert route.call_count == 1
    assert isinstance(errors[-1], RateLimited)


def test_rate_limit_bucket_is_shared_per_marketplace(redis, clock, errors, respx_mock):
    a = make_client(redis, clock, errors, rate_per_s=0.1, burst=1)
    b = make_client(redis, clock, errors, rate_per_s=0.1, burst=1)
    other = make_client(redis, clock, errors, marketplace="amazon", rate_per_s=0.1, burst=1)
    respx_mock.get("https://api.test/x").mock(return_value=httpx.Response(200))
    a.request("GET", "/x", operation="t")
    with pytest.raises(RateLimited):
        b.request("GET", "/x", operation="t")
    other.request("GET", "/x", operation="t")


@pytest.mark.parametrize(
    "exc", [httpx.TooManyRedirects("loop"), httpx.DecodingError("bad gzip")], ids=type
)
def test_other_httpx_errors_become_non_retryable_upstream_error(
    redis, clock, errors, respx_mock, exc
):
    c = make_client(redis, clock, errors)
    route = respx_mock.get("https://api.test/x").mock(side_effect=exc)
    with pytest.raises(UpstreamError) as info:
        c.request("GET", "/x", operation="t")
    assert info.value.retryable is False and info.value.http_status is None
    assert route.call_count == 1
    assert len(errors) == 1 and errors[0] is info.value
    assert not redis.exists("cb:shopee:fails")


def test_breaker_counter_always_gets_ttl(redis, clock, errors, respx_mock):
    """INCR+EXPIRE atômicos: mesmo um contador órfão sem TTL ganha TTL na próxima falha."""
    redis.set("cb:shopee:fails", 1)  # simula INCR sem EXPIRE (crash entre os dois)
    c = make_client(redis, clock, errors, max_attempts=1, breaker_threshold=10)
    respx_mock.get("https://api.test/x").mock(return_value=httpx.Response(500))
    with pytest.raises(UpstreamError):
        c.request("GET", "/x", operation="t")
    assert int(redis.get("cb:shopee:fails")) == 2
    assert 0 < redis.ttl("cb:shopee:fails") <= 300
