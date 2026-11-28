"""Persistência de AffiliateLink."""

from app.affiliate.engine import (
    ChannelRef,
    find_link,
    generate_affiliate_link,
    persist_affiliate_link,
)
from app.connectors.mock import ShopeeMock
from app.publishing.config import load_publishing_config
from tests.db.publishing_helpers import NOW, mk_channel, mk_deal

AFF = load_publishing_config().affiliate


def _gen(channel, deal, origin="mock"):
    return generate_affiliate_link(
        ShopeeMock(),
        canonical_url="https://shopee.com.br/product/1/123",
        marketplace="shopee",
        data_origin=origin,
        channel=ChannelRef(id=channel.id, type=channel.type),
        deal_id=deal.id,
        cfg=AFF,
    )


def test_persist_valid_link(db_session, shopee):
    deal = mk_deal(db_session, shopee, origin="mock")
    channel = mk_channel(db_session)
    link = persist_affiliate_link(
        db_session, _gen(channel, deal), deal_id=deal.id, channel_id=channel.id, now=NOW
    )
    assert link.status == "valid" and link.validated_at == NOW
    assert link.generated_by == "mock" and link.sub_ids == [
        f"ch{channel.id}",
        "zapofertas",
        str(deal.id),
    ]
    assert find_link(db_session, deal.id, channel.id).id == link.id


def test_persist_invalid_link(db_session, shopee):
    deal = mk_deal(db_session, shopee, origin="mock")
    channel = mk_channel(db_session, type="dry_run")
    out = _gen(channel, deal, origin="real")  # host mock com deal real → inválido
    link = persist_affiliate_link(db_session, out, deal_id=deal.id, channel_id=channel.id, now=NOW)
    assert link.status == "invalid" and link.validated_at is None
    assert find_link(db_session, deal.id, channel.id).status == "invalid"
