"""Kill switch global: Settings.kill_switch OU flag no Redis (fail-closed)."""

import fakeredis
import pytest
import redis as redis_lib

from app.publishing.killswitch import (
    KILL_SWITCH_KEY,
    is_publishing_blocked,
    kill_switch_status,
    main,
    set_kill_switch,
)


@pytest.fixture
def settings(base_env):
    from app.core.config import Settings

    return Settings()


@pytest.fixture
def r():
    return fakeredis.FakeRedis()


class _BrokenRedis:
    def get(self, *_a, **_k):
        raise redis_lib.ConnectionError("down")

    set = delete = get


def test_off_by_default(settings, r):
    st = kill_switch_status(settings, r)
    assert (st.settings_flag, st.redis_flag, st.active) == (False, False, False)
    assert not is_publishing_blocked(settings, r)


def test_redis_flag_blocks(settings, r):
    set_kill_switch(r, True, reason="teste")
    st = kill_switch_status(settings, r)
    assert st.redis_flag is True and st.active and st.detail["reason"] == "teste"
    assert is_publishing_blocked(settings, r)
    set_kill_switch(r, False)
    assert not r.exists(KILL_SWITCH_KEY)
    assert not is_publishing_blocked(settings, r)


def test_settings_flag_blocks(base_env, r):
    from app.core.config import Settings

    base_env.setenv("KILL_SWITCH", "true")
    assert is_publishing_blocked(Settings(), r)


def test_redis_down_is_fail_closed(settings):
    st = kill_switch_status(settings, _BrokenRedis())
    assert st.redis_flag is None and st.active
    assert is_publishing_blocked(settings, _BrokenRedis())


def test_cli_on_status_off(settings, r, capsys):
    assert main(["on", "--reason", "manutenção"], settings=settings, redis=r) == 0
    assert main(["status"], settings=settings, redis=r) == 0
    out = capsys.readouterr().out
    assert "ATIVO" in out and "manutenção" in out
    assert main(["off"], settings=settings, redis=r) == 0
    assert main(["status"], settings=settings, redis=r) == 0
    assert "inativo" in capsys.readouterr().out


def test_cli_redis_down_on_off_fails(settings, capsys):
    assert main(["on"], settings=settings, redis=_BrokenRedis()) == 2


def test_cli_usage_error(settings, r):
    with pytest.raises(SystemExit) as exc:
        main(["talvez"], settings=settings, redis=r)
    assert exc.value.code == 2
