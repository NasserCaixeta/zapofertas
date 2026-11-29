"""Códigos estáveis de motivo da publicação (skips do enqueue, falhas do dispatch)."""

from enum import StrEnum


class PublishReason(StrEnum):
    # Salvaguardas globais e do canal.
    KILL_SWITCH = "kill_switch"
    CHANNEL_PAUSED = "channel_paused"
    CHANNEL_UNAUTHORIZED = "channel_unauthorized"
    OUTSIDE_ACTIVE_HOURS = "outside_active_hours"
    INVALID_ACTIVE_HOURS = "invalid_active_hours"
    DAILY_LIMIT = "daily_limit"
    GLOBAL_DAILY_LIMIT = "global_daily_limit"
    MIN_INTERVAL = "min_interval"
    CHANNEL_BUSY = "channel_busy"
    MOCK_ON_REAL_CHANNEL = "mock_on_real_channel"
    # Dedup / anti-spam.
    ALREADY_ENQUEUED = "already_enqueued"
    LISTING_ALREADY_QUEUED = "listing_already_queued"
    REPUBLISH_TOO_SOON = "republish_too_soon"
    PRODUCT_RECENTLY_PUBLISHED = "product_recently_published"
    # Link de afiliado.
    CONNECTOR_ORIGIN_MISMATCH = "connector_origin_mismatch"
    AFFILIATE_UNSUPPORTED = "affiliate_unsupported"
    AFFILIATE_LINK_FAILED = "affiliate_link_failed"
    AFFILIATE_LINK_INVALID = "affiliate_link_invalid"
    # Revalidação just-in-time.
    DEAL_NOT_APPROVED = "deal_not_approved"
    DEAL_SUPERSEDED = "deal_superseded"
    SNAPSHOT_STALE = "snapshot_stale"
    UNAVAILABLE = "unavailable"
    LINK_INVALID = "link_invalid"
    COUPON_EXPIRED = "coupon_expired"
    NO_FINAL_PRICE = "no_final_price"
    # Envio.
    PUBLISHER_REFUSED = "publisher_refused"
    PUBLISHER_ERROR = "publisher_error"
    MAX_ATTEMPTS = "max_attempts"
    REAPED_UNKNOWN = "reaped_unknown"
