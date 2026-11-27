import json

import structlog

from app.core.logging import bind_correlation_id, configure_logging, correlation_id


def test_log_line_is_json_with_correlation_id(capsys):
    configure_logging("INFO")
    bind_correlation_id("cid-1")
    structlog.get_logger().info("hello")
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert line["correlation_id"] == "cid-1" and line["event"] == "hello"
    assert line["level"] == "info" and "timestamp" in line


def test_bind_correlation_id_generates_uuid_hex():
    value = bind_correlation_id()
    assert len(value) == 32 and correlation_id.get() == value


def test_celery_signals_propagate_correlation_id(base_env):
    from app.core.config import get_settings

    get_settings.cache_clear()
    from app.worker import _inject_correlation_id, _restore_correlation_id

    bind_correlation_id("cid-celery")
    headers: dict = {}
    _inject_correlation_id(headers=headers)
    assert headers["correlation_id"] == "cid-celery"

    bind_correlation_id("outro")

    class _Req:
        correlation_id = "cid-celery"

    class _Task:
        request = _Req()

    _restore_correlation_id(task=_Task())
    assert correlation_id.get() == "cid-celery"
    get_settings.cache_clear()


def test_worker_broker_transport_is_importable(base_env):
    """Smoke: o broker do worker resolve o transporte Redis do kombu."""
    from app.core.config import get_settings

    get_settings.cache_clear()
    from app.worker import celery_app

    with celery_app.connection_for_write() as conn:
        assert conn.transport.driver_type == "redis"
    get_settings.cache_clear()
