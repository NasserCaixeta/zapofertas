def test_health_ok(client, monkeypatch):
    monkeypatch.setattr("app.api.main.check_db", lambda: True)
    monkeypatch.setattr("app.api.main.check_redis", lambda: True)
    r = client.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok", "db": True, "redis": True}


def test_health_degraded_returns_503(client, monkeypatch):
    monkeypatch.setattr("app.api.main.check_db", lambda: False)
    monkeypatch.setattr("app.api.main.check_redis", lambda: True)
    r = client.get("/health")
    assert r.status_code == 503 and r.json()["status"] == "degraded"


def test_request_gets_correlation_id_header(client, healthy):
    r = client.get("/health", headers={"X-Correlation-ID": "abc"})
    assert r.headers["X-Correlation-ID"] == "abc"


def test_correlation_id_generated_when_absent(client, healthy):
    r = client.get("/health")
    cid = r.headers["X-Correlation-ID"]
    assert len(cid) == 32 and int(cid, 16) >= 0


def test_unhandled_error_returns_json_with_correlation_id(client, monkeypatch):
    def boom():
        raise RuntimeError("falhou")

    monkeypatch.setattr("app.api.main.check_db", boom)
    monkeypatch.setattr("app.api.main.check_redis", lambda: True)
    r = client.get("/health", headers={"X-Correlation-ID": "cid-err"})
    assert r.status_code == 500
    assert r.json() == {"error": "internal_error", "correlation_id": "cid-err"}
    assert r.headers["X-Correlation-ID"] == "cid-err"
