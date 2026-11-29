"""Motor de afiliados: gera o link via conector, valida por marketplace e persiste.

Regras (design §5/§10, fase 5):
- só conectores que declaram `Capability.AFFILIATE_LINK` geram link; sem a capacidade o
  deal não é publicável (`affiliate_unsupported`);
- a URL (e a curta, se houver) precisa ser https, sem userinfo/porta, com host na allowlist
  do marketplace (exato ou subdomínio);
- o host dos mocks (`mock.zapofertas.invalid`) só vale para deal `mock` em canal `dry_run`;
- nunca se publica sem `affiliate_link.status = 'valid'`.

A checagem HEAD do link (design §9) depende de rede e fica para a fase 6, junto com a
proteção SSRF dos downloads.
"""

import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlsplit

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.affiliate.models import AffiliateLink
from app.connectors.base import Capability, MarketplaceConnector, SubIds
from app.publishing.config import AffiliateConfig

log = structlog.get_logger(__name__)

UNSUPPORTED = "affiliate_unsupported"
FAILED = "affiliate_link_failed"
INVALID = "affiliate_link_invalid"


@dataclass(frozen=True)
class ChannelRef:
    id: int
    type: str


@dataclass(frozen=True)
class LinkOutcome:
    ok: bool
    reason: str | None = None
    retryable: bool = False
    url: str | None = None
    short_url: str | None = None
    tracking_id: str | None = None
    sub_ids: list[str] = field(default_factory=list)
    generated_by: str | None = None
    detail: str | None = None

    @property
    def public_url(self) -> str | None:
        """URL que vai na mensagem: a curta, se houver."""
        return self.short_url or self.url


def _host_matches(host: str, allowed: str) -> bool:
    return host == allowed or host.endswith("." + allowed)


def validate_affiliate_url(
    url: str, *, marketplace: str, data_origin: str, channel_type: str, cfg: AffiliateConfig
) -> str | None:
    """None se válida; senão o código do problema."""
    if any(c.isspace() or unicodedata.category(c) in {"Cc", "Cf"} for c in (url or "")):
        return "invalid_characters"
    try:
        parts = urlsplit(url or "")
        port = parts.port
    except ValueError:
        return "not_https"
    if parts.scheme.lower() != "https" or not parts.hostname:
        return "not_https"
    if parts.username is not None or parts.password is not None:
        return "userinfo"
    if port not in (None, 443):
        return "bad_port"
    host = parts.hostname.lower().rstrip(".")
    if host == cfg.mock_host:
        if data_origin == "mock" and channel_type == "dry_run":
            return None
        return "mock_host_not_allowed"
    allowed = cfg.allowed_hosts.get(marketplace, [])  # type: ignore[call-overload]
    if any(_host_matches(host, a) for a in allowed):
        return None
    return "host_not_allowed"


def generate_affiliate_link(
    connector: MarketplaceConnector | None,
    *,
    canonical_url: str,
    marketplace: str,
    data_origin: str,
    channel: ChannelRef,
    deal_id: int,
    cfg: AffiliateConfig,
) -> LinkOutcome:
    if connector is None or Capability.AFFILIATE_LINK not in connector.capabilities:
        return LinkOutcome(ok=False, reason=UNSUPPORTED)
    sub_ids = SubIds(channel=f"ch{channel.id}", campaign=cfg.campaign, deal_id=deal_id)
    try:
        result = connector.make_affiliate_link(canonical_url, sub_ids)
    except Exception as exc:  # falha do conector: tenta de novo no próximo ciclo
        log.warning(
            "affiliate_link_failed", marketplace=marketplace, deal_id=deal_id, exc_info=True
        )
        return LinkOutcome(ok=False, reason=FAILED, retryable=True, detail=type(exc).__name__)

    url = str(result.url)
    short_url = str(result.short_url) if result.short_url else None
    base = {
        "url": url,
        "short_url": short_url,
        "tracking_id": result.tracking_id,
        "sub_ids": list(result.sub_ids),
        "generated_by": result.generated_by,
    }
    for candidate in (url, short_url):
        if candidate is None:
            continue
        problem = validate_affiliate_url(
            candidate,
            marketplace=marketplace,
            data_origin=data_origin,
            channel_type=channel.type,
            cfg=cfg,
        )
        if problem:
            log.warning(
                "affiliate_link_invalid", marketplace=marketplace, deal_id=deal_id, problem=problem
            )
            return LinkOutcome(ok=False, reason=INVALID, detail=problem, **base)
    return LinkOutcome(ok=True, **base)


def persist_affiliate_link(
    session: Session, outcome: LinkOutcome, *, deal_id: int, channel_id: int, now: datetime
) -> AffiliateLink:
    """Grava o link (válido ou inválido, para auditoria). Exige `outcome.url`."""
    if outcome.url is None:
        raise ValueError("outcome sem URL não é persistido")
    link = AffiliateLink(
        deal_id=deal_id,
        channel_id=channel_id,
        url=outcome.url,
        short_url=outcome.short_url,
        tracking_id=outcome.tracking_id,
        sub_ids=list(outcome.sub_ids),
        generated_by=outcome.generated_by or "api",
        validated_at=now if outcome.ok else None,
        status="valid" if outcome.ok else "invalid",
    )
    session.add(link)
    session.flush()
    return link


def find_link(session: Session, deal_id: int, channel_id: int) -> AffiliateLink | None:
    """Link mais recente do (deal, canal)."""
    return session.scalars(
        select(AffiliateLink)
        .where(AffiliateLink.deal_id == deal_id, AffiliateLink.channel_id == channel_id)
        .order_by(AffiliateLink.id.desc())
        .limit(1)
    ).first()
