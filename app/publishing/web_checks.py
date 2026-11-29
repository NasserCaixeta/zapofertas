"""Rede externa restrita a hosts aprovados e a endereços públicos fixados por requisição."""

import http.client
import ipaddress
import socket
import ssl
from urllib.parse import urljoin, urlsplit

_REDIRECTS = {301, 302, 303, 307, 308}


class LinkCheckUnavailable(RuntimeError):
    """Falha transitória na verificação de link, antes de qualquer envio."""


class PinnedConnection(http.client.HTTPSConnection):
    def __init__(self, hostname: str, address: str) -> None:
        super().__init__(hostname, timeout=3, context=ssl.create_default_context())
        self.address = address

    def connect(self) -> None:
        sock = socket.create_connection((self.address, 443), timeout=self.timeout)
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise


def connection_for(url: str, allowed_hosts: tuple[str, ...]) -> tuple[PinnedConnection, str] | None:
    if any(c.isspace() or ord(c) < 32 for c in url):
        return None
    parts = urlsplit(url)
    host = parts.hostname
    if (
        parts.scheme != "https"
        or not host
        or parts.username is not None
        or parts.password is not None
        or parts.port not in (None, 443)
        or not any(host == allowed or host.endswith("." + allowed) for allowed in allowed_hosts)
    ):
        return None
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    ips = [ipaddress.ip_address(item[4][0]) for item in addresses]
    if not ips or not all(ip.is_global and not ip.is_multicast for ip in ips):
        return None
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return PinnedConnection(host, str(ips[0])), path


def affiliate_link_is_reachable(url: str, allowed_hosts: tuple[str, ...]) -> bool:
    try:
        for _ in range(4):
            target = connection_for(url, allowed_hosts)
            if target is None:
                return False
            connection, path = target
            try:
                connection.request("HEAD", path)
                with connection.getresponse() as response:
                    if response.status >= 500 or response.status in (408, 429):
                        raise LinkCheckUnavailable
                    if 200 <= response.status < 300:
                        return True
                    location = response.headers.get("Location")
                    if response.status not in _REDIRECTS or not location:
                        return False
                    url = urljoin(url, location)
            finally:
                connection.close()
    except ValueError:
        return False
    except (OSError, http.client.HTTPException):
        raise LinkCheckUnavailable from None
    return False
