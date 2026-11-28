import fakeredis

from app.core.locks import redis_lock


def test_lock_is_exclusive_and_released():
    r = fakeredis.FakeRedis()
    with redis_lock(r, "lock:x", 60) as first:
        assert first is True
        with redis_lock(r, "lock:x", 60) as second:
            assert second is False
        assert r.exists("lock:x")  # quem não pegou o lock não o libera
        assert 0 < r.ttl("lock:x") <= 60
    assert not r.exists("lock:x")
    with redis_lock(r, "lock:x", 60) as again:
        assert again is True


def test_lock_not_released_by_other_owner():
    r = fakeredis.FakeRedis()
    first = redis_lock(r, "lock:y", 60)
    assert first.__enter__() is True
    r.delete("lock:y")  # simula expiração do TTL
    second = redis_lock(r, "lock:y", 60)
    assert second.__enter__() is True
    first.__exit__(None, None, None)
    assert r.exists("lock:y")  # o primeiro não apaga o lock do segundo
    second.__exit__(None, None, None)
    assert not r.exists("lock:y")


def test_lock_released_on_exception():
    r = fakeredis.FakeRedis()
    try:
        with redis_lock(r, "lock:z", 60):
            raise RuntimeError
    except RuntimeError:
        pass
    assert not r.exists("lock:z")


class _BrokenRelease(fakeredis.FakeRedis):
    def eval(self, *args, **kwargs):
        raise ConnectionError("redis caiu")


def _held():
    with redis_lock(_BrokenRelease(), "lock:w", 60) as ok:
        assert ok
        return "resultado"


def test_release_failure_does_not_mask_result():
    from structlog.testing import capture_logs

    with capture_logs() as logs:
        assert _held() == "resultado"
    assert any(e["event"] == "lock_release_failed" for e in logs)


def test_release_failure_does_not_mask_task_exception():
    import pytest

    with pytest.raises(ValueError, match="da task"), redis_lock(_BrokenRelease(), "lock:v", 60):
        raise ValueError("erro da task")
