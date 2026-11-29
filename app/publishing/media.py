"""Baixa imagens de CDNs aprovadas com tamanho e formato limitados."""

import http.client
from dataclasses import dataclass

from app.publishing.web_checks import connection_for

MAX_BYTES = 5 * 1024 * 1024
_IMAGE_TYPES = {
    "image/jpeg": ("oferta.jpg", b"\xff\xd8\xff"),
    "image/png": ("oferta.png", b"\x89PNG\r\n\x1a\n"),
}


@dataclass(frozen=True)
class Image:
    name: str
    content_type: str
    content: bytes


def download_image(url: str | None, allowed_hosts: tuple[str, ...]) -> Image | None:
    if not url or not allowed_hosts:
        return None
    try:
        target = connection_for(url, allowed_hosts)
        if target is None:
            return None
        connection, path = target
        try:
            connection.request("GET", path, headers={"Accept": "image/jpeg, image/png"})
            with connection.getresponse() as response:
                kind = response.headers.get_content_type()
                if response.status != 200 or kind not in _IMAGE_TYPES:
                    return None
                body = response.read(MAX_BYTES + 1)
                name, magic = _IMAGE_TYPES[kind]
                if len(body) <= MAX_BYTES and body.startswith(magic):
                    return Image(name, kind, body)
        finally:
            connection.close()
    except (OSError, ValueError, http.client.HTTPException):
        return None
    return None
