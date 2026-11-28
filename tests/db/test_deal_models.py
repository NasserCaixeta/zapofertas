from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.affiliate.models import AffiliateLink
from app.catalog.models import Listing
from app.core.models_base import utcnow
from app.curation.models import Coupon, Deal, DealScore
from app.discovery.models import WatchlistItem
from app.pricing.models import PriceSnapshot, RetentionPolicy
from app.publishing.models import Channel, Publication
from tests.db.conftest import mk_listing


def _deal(db_session, listing: Listing, origin: str) -> Deal:
    snap = PriceSnapshot(
        listing=listing,
        price=Decimal("999.90"),
        available=True,
        source="mock" if origin == "mock" else "api",
        data_origin=origin,
        observed_at=utcnow(),
    )
    deal = Deal(snapshot=snap, listing=listing, status="approved", data_origin=origin)
    db_session.add(deal)
    db_session.flush()
    return deal


def _channel(db_session, type_: str, external_id: str, authorized: bool) -> Channel:
    ch = Channel(
        type=type_,
        name=external_id,
        external_id=external_id,
        authorized=authorized,
        daily_limit=20,
        min_interval_s=900,
        active_hours={"start": "08:00", "end": "22:00"},
    )
    db_session.add(ch)
    db_session.flush()
    return ch


def _publication(deal: Deal, channel: Channel, key: str = "k1") -> Publication:
    return Publication(
        deal=deal,
        channel=channel,
        listing_id=deal.listing_id,
        idempotency_key=key,
        status="pending",
        scheduled_at=utcnow(),
    )


@pytest.fixture
def mock_deal(db_session, listing):
    return _deal(db_session, listing, "mock")


@pytest.fixture
def real_deal(db_session, shopee):
    return _deal(db_session, mk_listing(shopee, "real-1", data_origin="real"), "real")


@pytest.fixture
def wa_channel_authorized(db_session):
    return _channel(db_session, "whatsapp_group", "120363000000000001@g.us", authorized=True)


@pytest.fixture
def wa_channel_unauthorized(db_session):
    return _channel(db_session, "whatsapp_group", "120363000000000002@g.us", authorized=False)


@pytest.fixture
def dry_run_channel(db_session):
    return _channel(db_session, "dry_run", "dry-run", authorized=False)


def test_mock_deal_to_whatsapp_channel_is_rejected_by_db(
    db_session, mock_deal, wa_channel_authorized
):
    db_session.add(
        Publication(
            deal=mock_deal,
            channel=wa_channel_authorized,
            listing_id=mock_deal.listing_id,
            idempotency_key="k1",
            status="pending",
            scheduled_at=utcnow(),
        )
    )
    with pytest.raises(DBAPIError, match="mock deal cannot be published"):
        db_session.flush()


def test_mock_deal_to_dry_run_channel_is_allowed(db_session, mock_deal, dry_run_channel):
    pub = _publication(mock_deal, dry_run_channel)
    db_session.add(pub)
    db_session.flush()
    db_session.refresh(pub)
    assert pub.id is not None and pub.attempts == 0


def test_real_deal_to_authorized_channel_is_allowed(db_session, real_deal, wa_channel_authorized):
    db_session.add(_publication(real_deal, wa_channel_authorized))
    db_session.flush()


def test_unauthorized_channel_is_rejected_by_db(db_session, real_deal, wa_channel_unauthorized):
    db_session.add(_publication(real_deal, wa_channel_unauthorized))
    with pytest.raises(DBAPIError, match="channel not authorized"):
        db_session.flush()


def test_update_moving_mock_deal_to_real_channel_is_rejected(
    db_session, mock_deal, dry_run_channel, wa_channel_authorized
):
    pub = _publication(mock_deal, dry_run_channel)
    db_session.add(pub)
    db_session.flush()
    pub.channel = wa_channel_authorized
    with pytest.raises(DBAPIError, match="mock deal cannot be published"):
        db_session.flush()


def test_deauthorized_channel_blocks_sending_but_allows_failing(
    db_session, real_deal, wa_channel_authorized
):
    pub = _publication(real_deal, wa_channel_authorized)
    db_session.add(pub)
    db_session.flush()
    wa_channel_authorized.authorized = False
    db_session.flush()
    pub.status = "failed"
    db_session.flush()  # registrar falha continua possível
    pub.status = "sending"
    with pytest.raises(DBAPIError, match="channel not authorized"):
        db_session.flush()


def test_idempotency_key_unique(db_session, mock_deal, dry_run_channel):
    db_session.add(_publication(mock_deal, dry_run_channel, key="same"))
    db_session.flush()
    db_session.add(_publication(mock_deal, dry_run_channel, key="same"))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_deal_defaults_and_score(db_session, mock_deal):
    db_session.add(
        DealScore(deal=mock_deal, components={"discount": 0.8}, weights={"discount": 30}, total=24)
    )
    db_session.flush()
    db_session.refresh(mock_deal)
    assert mock_deal.rejection_reasons == [] and mock_deal.created_at is not None
    assert mock_deal.score_breakdown.total == 24


def test_one_deal_per_snapshot(db_session, mock_deal):
    db_session.add(
        Deal(
            snapshot_id=mock_deal.snapshot_id,
            listing=mock_deal.listing,
            status="candidate",
            data_origin="mock",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_auxiliary_tables(db_session, shopee, listing, mock_deal, dry_run_channel):
    db_session.add_all(
        [
            Coupon(
                marketplace=shopee,
                listing=listing,
                code="TECH10",
                discount_pct=Decimal("10.00"),
                is_public=True,
                data_origin="mock",
            ),
            AffiliateLink(
                deal=mock_deal,
                channel=dry_run_channel,
                url="https://mock.zapofertas.invalid/shopee/listing-1?sub=dry",
                sub_ids=["dry"],
                generated_by="mock",
                status="valid",
            ),
            WatchlistItem(listing=listing),
            RetentionPolicy(marketplace=shopee, raw_payload_days=7, snapshot_days=365),
        ]
    )
    db_session.flush()
    item = db_session.query(WatchlistItem).one()
    db_session.refresh(item)
    assert item.interval_minutes == 120 and item.active is True


def test_channel_type_change_with_inflight_publication_is_rejected(
    db_session, mock_deal, dry_run_channel
):
    pub = _publication(mock_deal, dry_run_channel)
    pub.status = "sending"
    db_session.add(pub)
    db_session.flush()
    with pytest.raises(DBAPIError, match="channel type cannot change"):
        db_session.execute(
            text("UPDATE channel SET type = 'whatsapp_group', authorized = true WHERE id = :id"),
            {"id": dry_run_channel.id},
        )


def test_channel_type_change_without_inflight_publications_is_allowed(
    db_session, mock_deal, dry_run_channel
):
    pub = _publication(mock_deal, dry_run_channel)
    pub.status = "sent"
    db_session.add(pub)
    db_session.flush()
    db_session.execute(
        text("UPDATE channel SET type = 'telegram_channel' WHERE id = :id"),
        {"id": dry_run_channel.id},
    )


def test_channel_other_updates_with_inflight_publication_are_allowed(
    db_session, mock_deal, dry_run_channel
):
    db_session.add(_publication(mock_deal, dry_run_channel))
    db_session.flush()
    dry_run_channel.paused = True
    db_session.flush()
