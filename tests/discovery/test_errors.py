from structlog.testing import capture_logs

from app.connectors.errors import UpstreamError
from app.discovery.errors import make_error_hook


def _broken_factory():
    raise ConnectionError("banco fora")


def test_error_recorder_write_failure_is_logged_not_raised():
    hook = make_error_hook(_broken_factory, marketplace_id=1, run_id=2)
    err = UpstreamError("shopee", "discover", retryable=True, http_status=503)
    with capture_logs() as logs:
        hook(err)  # não pode propagar para o conector
    assert hook.count == 0  # não gravou: o serviço conta quando a exceção subir
    assert any(e["event"] == "integration_error_not_recorded" for e in logs)
    assert not getattr(err, "_zapofertas_recorded", False)  # o serviço ainda tentará gravar
