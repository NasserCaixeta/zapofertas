import socket
from email.message import Message
from io import BytesIO

import pytest

from app.publishing import media, web_checks


@pytest.mark.parametrize(
    "url",
    [
        "http://cdn.example.test/file",
        "https://cdn.example.test.other.test/file",
        "https://user@cdn.example.test/file",
        "https://cdn.example.test:8888/file",
    ],
)
def test_rejects_urls_before_dns(url, monkeypatch):
    def fail(*_args, **_kwargs):
        pytest.fail("DNS consultado para URL bloqueada")

    monkeypatch.setattr(web_checks.socket, "getaddrinfo", fail)
    assert media.download_image(url, ("cdn.example.test",)) is None


def test_rejects_mixed_public_and_private_dns(monkeypatch):
    monkeypatch.setattr(
        web_checks.socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (None, None, None, None, ("8.8.8.8", 443)),
            (None, None, None, None, ("127.0.0.1", 443)),
        ],
    )

    def fail(*_args):
        pytest.fail("conexão iniciada com DNS inseguro")

    monkeypatch.setattr(web_checks, "PinnedConnection", fail)
    assert media.download_image("https://cdn.example.test/file", ("cdn.example.test",)) is None


def test_uses_pinned_ip_and_rejects_redirect(monkeypatch):
    monkeypatch.setattr(
        web_checks.socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [(socket.AF_INET, None, None, None, ("8.8.8.8", 443))],
    )
    calls = []

    class Response(BytesIO):
        status = 302
        headers = Message()

    class Connection:
        def __init__(self, host, ip):
            calls.append((host, ip))

        def request(self, method, path, *, headers):
            calls.append((method, path))

        def getresponse(self):
            return Response()

        def close(self):
            pass

    monkeypatch.setattr(web_checks, "PinnedConnection", Connection)
    assert media.download_image("https://cdn.example.test/file", ("cdn.example.test",)) is None
    assert calls == [("cdn.example.test", "8.8.8.8"), ("GET", "/file")]
