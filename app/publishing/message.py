"""Mensagem da oferta (pt-BR): só dados verificados, linhas opcionais, escaping por formato.

- Template = lista de linhas `str.format` com campos simples (validados em
  `app.publishing.config`). Uma linha some se algum campo dela estiver vazio; linhas em
  branco consecutivas colapsam.
- O rodapé obrigatório (`FOOTER_LINES`) é anexado aqui, nunca pelo template.
- Preço de referência = menor mediana (30/90 dias) do histórico próprio gravada pela
  curadoria — não o "De" do marketplace (`list_price` só aparece se o template o rotular).
- Texto vindo do marketplace (título, vendedor, cupom) é saneado: quebras/controles viram
  espaço e a marcação do formato é neutralizada (WhatsApp: remove `*_~\\``; Telegram HTML:
  `html.escape`). A URL do link já foi validada pela allowlist e não é alterada no WhatsApp.
- Imagem: só a URL (download com proteção SSRF é da fase 6).
"""

import html
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_DOWN, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalog.models import Listing, Marketplace, Seller
from app.curation.models import Deal, DealScore
from app.pricing.coupons import apply_coupon, find_public_coupon
from app.pricing.models import PriceSnapshot
from app.publishing.config import TemplateConfig, template_fields

FOOTER_LINES: tuple[str, ...] = (
    "Link de afiliado: podemos receber comissão por compras feitas por ele.",
    "Publicidade | Preço sujeito a alteração.",
)
CONDITION_LABELS: dict[str, str] = {
    "app_only": "só no app",
    "pix": "pagamento via Pix",
    "new_users": "só para novos usuários",
    "members": "só para membros/assinantes",
}
MAX_TITLE = 150
_WA_MARKUP = re.compile(r"[*_~`]")
_SPACES = re.compile(r"\s+")


@dataclass(frozen=True)
class MessageData:
    title: str
    marketplace_name: str
    seller_name: str | None
    final_price: Decimal
    shipping_cost: Decimal | None
    estimated_taxes: Decimal | None
    reference_price: Decimal | None
    reference_window_days: int | None
    coupon_code: str | None
    conditions: tuple[str, ...]
    affiliate_url: str
    image_url: str | None
    list_price: Decimal | None = None


@dataclass(frozen=True)
class RenderedMessage:
    text: str
    image_url: str | None


def format_brl(value: Decimal) -> str:
    q = value.quantize(Decimal("0.01"))
    integer, _, cents = f"{q:,.2f}".partition(".")
    return f"R$ {integer.replace(',', '.')},{cents}"


def _clean(text: str | None, *, limit: int | None = None) -> str:
    if not text:
        return ""
    chars = (" " if unicodedata.category(c) in {"Cc", "Cf", "Zl", "Zp"} else c for c in text)
    out = _SPACES.sub(" ", "".join(chars)).strip()
    if limit and len(out) > limit:
        out = out[: limit - 1].rstrip() + "…"
    return out


def _escape(value: str, fmt: str) -> str:
    if fmt == "whatsapp":
        return _SPACES.sub(" ", _WA_MARKUP.sub("", value)).strip()
    if fmt == "telegram_html":
        return html.escape(value, quote=True)
    return value


def _price_note(data: MessageData) -> str:
    parts: list[str] = []
    if data.shipping_cost is None:
        parts.append("frete não incluso")
    elif data.shipping_cost == 0:
        parts.append("frete grátis")
    else:
        parts.append("frete incluso")
    if data.estimated_taxes is not None:
        parts.append("inclui impostos de importação estimados")
    return ", ".join(parts)


def _discount_pct(data: MessageData) -> str:
    ref = data.reference_price
    if not ref or ref <= 0:
        return ""
    pct = ((ref - data.final_price) / ref * 100).to_integral_value(rounding=ROUND_DOWN)
    return f"{pct}%" if pct >= 1 else ""


def _fields(data: MessageData, fmt: str) -> dict[str, str]:
    untrusted = {
        "title": _clean(data.title, limit=MAX_TITLE),
        "seller": _clean(data.seller_name),
        "store": _clean(data.marketplace_name),
        "conditions": ", ".join(
            CONDITION_LABELS[c] for c in dict.fromkeys(data.conditions) if c in CONDITION_LABELS
        ),
    }
    ours = {
        "final_price": format_brl(data.final_price),
        "price_note": _price_note(data),
        "reference_price": format_brl(data.reference_price) if data.reference_price else "",
        "reference_label": (
            f"mediana de {data.reference_window_days} dias"
            if data.reference_price and data.reference_window_days
            else ""
        ),
        "discount_pct": _discount_pct(data),
        "list_price": format_brl(data.list_price) if data.list_price else "",
    }
    values = {k: _escape(v, fmt) for k, v in {**untrusted, **ours}.items()}
    coupon = _clean(data.coupon_code)
    if fmt == "whatsapp" and coupon and _WA_MARKUP.search(coupon) and "`" not in coupon:
        values["coupon_code"] = f"`{coupon}`"
    else:
        values["coupon_code"] = _escape(coupon, fmt)
    link = data.affiliate_url
    values["affiliate_link"] = html.escape(link, quote=True) if fmt == "telegram_html" else link
    return values


def render_message(data: MessageData, template: TemplateConfig) -> RenderedMessage:
    values = _fields(data, template.format)
    lines: list[str] = []
    for line in template.lines:
        names = template_fields(line)
        if any(not values.get(n) for n in names):
            continue
        lines.append(line.format_map(values) if names else line)
    lines += ["", *FOOTER_LINES]
    collapsed: list[str] = []
    for line in lines:
        if line.strip() == "" and (not collapsed or collapsed[-1] == ""):
            continue
        collapsed.append(line.rstrip() if line.strip() else "")
    return RenderedMessage(text="\n".join(collapsed).strip("\n"), image_url=data.image_url)


def _reference(inputs: dict[str, Any]) -> tuple[Decimal | None, int | None]:
    best: tuple[Decimal, int] | None = None
    for key, days in (("median_30d", 30), ("median_90d", 90)):
        raw = inputs.get(key)
        if raw is None:
            continue
        value = Decimal(str(raw))
        if value > 0 and (best is None or value < best[0]):
            best = (value, days)
    return best if best else (None, None)


def applied_coupon_is_valid(
    session: Session, *, snapshot: PriceSnapshot, listing: Listing, now: datetime
) -> bool:
    """Confirma o cupom exato que sustenta o preço publicado."""
    if snapshot.price_with_coupon is None:
        return True
    if not snapshot.coupon_code:
        return False
    coupon = find_public_coupon(
        session,
        marketplace_id=listing.marketplace_id,
        listing_id=listing.id,
        code=snapshot.coupon_code,
        now=now,
        data_origin=snapshot.data_origin,
    )
    return coupon is not None and apply_coupon(snapshot.price, coupon) == snapshot.price_with_coupon


def load_message_data(
    session: Session, *, deal_id: int, affiliate_url: str, now: datetime
) -> MessageData:
    row = session.execute(
        select(Deal, PriceSnapshot, Listing, Marketplace, Seller, DealScore)
        .join(PriceSnapshot, PriceSnapshot.id == Deal.snapshot_id)
        .join(Listing, Listing.id == Deal.listing_id)
        .join(Marketplace, Marketplace.id == Listing.marketplace_id)
        .outerjoin(Seller, Seller.id == Listing.seller_id)
        .outerjoin(DealScore, DealScore.deal_id == Deal.id)
        .where(Deal.id == deal_id)
    ).one()
    deal, snap, listing, marketplace, seller, breakdown = row
    inputs = (breakdown.components or {}).get("inputs", {}) if breakdown else {}
    reference, window = _reference(inputs)

    coupon_code = None
    if snap.coupon_code and snap.price_with_coupon is not None:
        coupon = find_public_coupon(
            session,
            marketplace_id=listing.marketplace_id,
            listing_id=listing.id,
            code=snap.coupon_code,
            now=now,
            data_origin=deal.data_origin,
        )
        coupon_code = coupon.code if coupon is not None else None

    return MessageData(
        title=listing.title,
        marketplace_name=marketplace.name,
        seller_name=seller.name if seller else None,
        final_price=snap.final_price if snap.final_price is not None else snap.price,
        shipping_cost=snap.shipping_cost,
        estimated_taxes=snap.estimated_taxes,
        reference_price=reference,
        reference_window_days=window,
        coupon_code=coupon_code,
        conditions=tuple(snap.conditions or ()),
        affiliate_url=affiliate_url,
        image_url=listing.image_url,
        list_price=snap.list_price,
    )
