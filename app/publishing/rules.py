"""Regras puras da publicação: idempotência, janela de horário, limites e republicação."""

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.publishing.config import Rules
from app.publishing.reasons import PublishReason

# Publicação "em fila" (ainda pode sair): bloqueia outra do mesmo listing no canal.
QUEUED_STATUSES = frozenset({"pending", "sending", "failed_retryable"})
_HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def price_bucket(final_price: Decimal) -> str:
    """Preço final truncado (para baixo) a 3 algarismos significativos, sem expoente.

    R$ 1.234,56 → "1230"; R$ 99,90 → "99.9"; R$ 7,49 → "7.49". Variações menores que
    ~1% caem no mesmo bucket (mesma chave de idempotência); quedas maiores geram outra.
    """
    if final_price <= 0:
        raise ValueError("preço final precisa ser > 0")
    step = Decimal(1).scaleb(final_price.adjusted() - 2)
    bucket = (final_price / step).to_integral_value(rounding=ROUND_DOWN) * step
    return format(bucket.normalize(), "f")


def _norm_coupon(code: str | None) -> str:
    return (code or "").strip().upper()


def idempotency_key(channel_id: int, listing_id: int, bucket: str, coupon_code: str | None) -> str:
    raw = f"v1|{channel_id}|{listing_id}|{bucket}|{_norm_coupon(coupon_code)}"
    return hashlib.sha256(raw.encode()).hexdigest()


@dataclass(frozen=True)
class ActiveHours:
    start: time
    end: time  # exclusivo; end < start atravessa a meia-noite
    tz: ZoneInfo


def _hhmm(value: Any) -> time:
    match = _HHMM.match(str(value)) if isinstance(value, str) else None
    if not match:
        raise ValueError(f"horário inválido (use HH:MM): {value!r}")
    return time(int(match[1]), int(match[2]))


def parse_active_hours(raw: Mapping[str, Any], default_tz: str) -> ActiveHours | None:
    """`{}` → None (sempre ativo); `{"start": "08:00", "end": "22:00", "tz"?: "..."}`."""
    if not raw:
        return None
    extra = set(raw) - {"start", "end", "tz"}
    if extra:
        raise ValueError(f"chaves desconhecidas em active_hours: {sorted(extra)}")
    start, end = _hhmm(raw.get("start")), _hhmm(raw.get("end"))
    if start == end:
        raise ValueError("active_hours com start == end é ambíguo (use {} para 24 h)")
    try:
        tz = ZoneInfo(str(raw.get("tz") or default_tz))
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"timezone inválido em active_hours: {raw.get('tz')!r}") from exc
    return ActiveHours(start, end, tz)


def within_active_hours(ah: ActiveHours | None, now: datetime) -> bool:
    if ah is None:
        return True
    local = now.astimezone(ah.tz).time()
    if ah.start < ah.end:
        return ah.start <= local < ah.end
    return local >= ah.start or local < ah.end


def local_day_start(now: datetime, tz: ZoneInfo) -> datetime:
    local = now.astimezone(tz)
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


def jitter_s(publication_id: int, max_s: int) -> int:
    """Jitter determinístico (reprodutível em teste e entre workers)."""
    if max_s <= 0:
        return 0
    digest = hashlib.sha256(f"jitter|{publication_id}".encode()).hexdigest()
    return int(digest[:8], 16) % (max_s + 1)


def next_send_at(
    last_attempt_at: datetime | None,
    last_publication_id: int | None,
    min_interval_s: int,
    jitter_max_s: int,
) -> datetime | None:
    """Instante a partir do qual o canal pode enviar de novo (None = já pode)."""
    if last_attempt_at is None:
        return None
    jitter = jitter_s(last_publication_id, jitter_max_s) if min_interval_s > 0 else 0
    return last_attempt_at + timedelta(seconds=min_interval_s + jitter)


@dataclass(frozen=True)
class LastPublication:
    at: datetime
    final_price: Decimal | None
    coupon_code: str | None
    status: str


def republish_decision(
    last: LastPublication | None,
    *,
    final_price: Decimal,
    coupon_code: str | None,
    now: datetime,
    rules: Rules,
) -> PublishReason | None:
    """None = pode publicar o listing de novo neste canal (design §9)."""
    if last is None:
        return None
    if last.status in QUEUED_STATUSES:
        return PublishReason.LISTING_ALREADY_QUEUED
    if now - last.at >= timedelta(hours=rules.min_republish_hours):
        return None
    drop_limit = (last.final_price or 0) * (1 - rules.republish_price_drop_pct)
    if last.final_price and last.final_price > 0 and final_price <= drop_limit:
        return None
    new_coupon = _norm_coupon(coupon_code)
    if new_coupon and new_coupon != _norm_coupon(last.coupon_code):
        return None
    return PublishReason.REPUBLISH_TOO_SOON


def retry_delay_s(attempts: int, base_s: int, max_s: int) -> int:
    return min(base_s * 2 ** max(attempts - 1, 0), max_s)
