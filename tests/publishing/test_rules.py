"""Regras puras: bucket de preço, chave de idempotência, janela, intervalo, republicação."""

import hashlib
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from app.publishing.config import Rules
from app.publishing.reasons import PublishReason
from app.publishing.rules import (
    LastPublication,
    idempotency_key,
    jitter_s,
    local_day_start,
    next_send_at,
    parse_active_hours,
    price_bucket,
    republish_decision,
    retry_delay_s,
    within_active_hours,
)

SP = "America/Sao_Paulo"
RULES = Rules()
NOW = datetime(2026, 11, 28, 15, 0, tzinfo=UTC)  # 12:00 em São Paulo


@pytest.mark.parametrize(
    ("price", "bucket"),
    [
        ("1234.56", "1230"),
        ("1239.99", "1230"),
        ("99.90", "99.9"),
        ("99.99", "99.9"),
        ("7.49", "7.49"),
        ("1000", "1000"),
        ("1000.00", "1000"),
        ("0.05", "0.05"),
        ("12345.67", "12300"),
        ("100.00", "100"),
    ],
)
def test_price_bucket(price, bucket):
    assert price_bucket(Decimal(price)) == bucket


def test_price_bucket_rejects_non_positive():
    with pytest.raises(ValueError):
        price_bucket(Decimal("0"))


def test_idempotency_key():
    key = idempotency_key(1, 2, "1230", None)
    assert key == hashlib.sha256(b"v1|1|2|1230|").hexdigest() and len(key) == 64
    assert key == idempotency_key(1, 2, "1230", "")
    assert idempotency_key(1, 2, "1230", " tech10 ") == idempotency_key(1, 2, "1230", "TECH10")
    assert (
        len(
            {
                key,
                idempotency_key(9, 2, "1230", None),
                idempotency_key(1, 9, "1230", None),
                idempotency_key(1, 2, "1240", None),
                idempotency_key(1, 2, "1230", "TECH10"),
            }
        )
        == 5
    )


def test_parse_active_hours():
    assert parse_active_hours({}, SP) is None
    ah = parse_active_hours({"start": "08:00", "end": "22:00"}, SP)
    assert ah.start == time(8) and ah.end == time(22) and ah.tz == ZoneInfo(SP)
    assert parse_active_hours({"start": "22:00", "end": "02:00", "tz": "UTC"}, SP).tz == ZoneInfo(
        "UTC"
    )


@pytest.mark.parametrize(
    "raw",
    [
        {"start": "08:00", "end": "08:00"},
        {"start": "8h", "end": "22:00"},
        {"start": "08:00"},
        {"start": "08:00", "end": "22:00", "tz": "Mars/X"},
        {"start": "08:00", "end": "22:00", "extra": 1},
    ],
)
def test_parse_active_hours_invalid(raw):
    with pytest.raises(ValueError):
        parse_active_hours(raw, SP)


@pytest.mark.parametrize(
    ("window", "utc_hour", "minute", "inside"),
    [
        (("08:00", "22:00"), 15, 0, True),  # 12:00 SP
        (("08:00", "22:00"), 11, 0, True),  # 08:00 SP (início inclusivo)
        (("08:00", "22:00"), 10, 59, False),  # 07:59 SP
        (("08:00", "22:00"), 1, 0, False),  # 22:00 SP (fim exclusivo)
        (("22:00", "02:00"), 2, 0, True),  # 23:00 SP (atravessa meia-noite)
        (("22:00", "02:00"), 4, 30, True),  # 01:30 SP
        (("22:00", "02:00"), 5, 0, False),  # 02:00 SP
        (("22:00", "02:00"), 15, 0, False),
    ],
)
def test_within_active_hours(window, utc_hour, minute, inside):
    ah = parse_active_hours({"start": window[0], "end": window[1]}, SP)
    now = datetime(2026, 11, 28, utc_hour, minute, tzinfo=UTC)
    assert within_active_hours(ah, now) is inside
    assert within_active_hours(None, now) is True


def test_local_day_start():
    # 01:00 UTC de 29/11 = 22:00 de 28/11 em SP → dia começa 28/11 03:00 UTC.
    start = local_day_start(datetime(2026, 11, 29, 1, 0, tzinfo=UTC), ZoneInfo(SP))
    assert start == datetime(2026, 11, 28, 3, 0, tzinfo=UTC)


def test_jitter_is_deterministic_and_bounded():
    values = {jitter_s(i, 90) for i in range(200)}
    assert all(0 <= v <= 90 for v in values) and len(values) > 30
    assert jitter_s(42, 90) == jitter_s(42, 90)
    assert jitter_s(42, 0) == 0


def test_next_send_at():
    assert next_send_at(None, None, 300, 90) is None
    at = next_send_at(NOW, 42, 300, 90)
    assert at == NOW + timedelta(seconds=300 + jitter_s(42, 90))
    assert next_send_at(NOW, 42, 0, 0) == NOW


def _last(hours_ago=1, price="1000.00", coupon=None, status="sent"):
    return LastPublication(
        at=NOW - timedelta(hours=hours_ago),
        final_price=Decimal(price),
        coupon_code=coupon,
        status=status,
    )


@pytest.mark.parametrize(
    ("last", "price", "coupon", "expected"),
    [
        (None, "1000.00", None, None),
        (_last(status="pending"), "500.00", None, PublishReason.LISTING_ALREADY_QUEUED),
        (_last(status="sending"), "500.00", None, PublishReason.LISTING_ALREADY_QUEUED),
        (_last(status="failed_retryable"), "500.00", None, PublishReason.LISTING_ALREADY_QUEUED),
        (_last(), "1000.00", None, PublishReason.REPUBLISH_TOO_SOON),
        (_last(), "951.00", None, PublishReason.REPUBLISH_TOO_SOON),  # queda de 4,9%
        (_last(), "950.00", None, None),  # queda de exatamente 5%
        (_last(status="unknown"), "1000.00", None, PublishReason.REPUBLISH_TOO_SOON),
        (_last(hours_ago=24), "1000.00", None, None),
        (_last(hours_ago=23), "1200.00", None, PublishReason.REPUBLISH_TOO_SOON),
        (_last(), "1000.00", "NOVO10", None),  # cupom novo
        (_last(coupon="NOVO10"), "1000.00", "NOVO10", PublishReason.REPUBLISH_TOO_SOON),
        (_last(coupon="NOVO10"), "1000.00", None, PublishReason.REPUBLISH_TOO_SOON),
        (_last(price="0"), "1000.00", None, PublishReason.REPUBLISH_TOO_SOON),
    ],
)
def test_republish_decision(last, price, coupon, expected):
    got = republish_decision(
        last, final_price=Decimal(price), coupon_code=coupon, now=NOW, rules=RULES
    )
    assert got == expected


def test_retry_delay():
    assert [retry_delay_s(a, 60, 1800) for a in (1, 2, 3, 6, 10)] == [60, 120, 240, 1800, 1800]
