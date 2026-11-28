"""load_message_data: referência = menor mediana; cupom só público, vigente e da mesma origem."""

from datetime import timedelta
from decimal import Decimal

import pytest

from app.curation.models import Coupon
from app.publishing.message import load_message_data
from tests.db.publishing_helpers import NOW, mk_deal

URL = "https://s.shopee.com.br/x"


def _coupon(db_session, marketplace, **kw):
    fields = {
        "marketplace_id": marketplace.id,
        "code": "TECH10",
        "discount_value": Decimal("50.00"),
        "is_public": True,
        "data_origin": "real",
    }
    fields.update(kw)
    db_session.add(Coupon(**fields))
    db_session.flush()


def _load(db_session, deal, now=NOW):
    return load_message_data(db_session, deal_id=deal.id, affiliate_url=URL, now=now)


def test_reference_is_lowest_median(db_session, shopee):
    deal = mk_deal(db_session, shopee, median_30d="1000.00", median_90d="900.00")
    data = _load(db_session, deal)
    assert data.reference_price == Decimal("900.00") and data.reference_window_days == 90
    assert data.final_price == Decimal("700.00") and data.marketplace_name == "Shopee"
    assert data.title == "Placa de Vídeo RTX 4070 Super" and data.seller_name == "Loja"
    assert data.image_url.startswith("https://cf.shopee.com.br/") and data.affiliate_url == URL


def test_no_medians_no_reference(db_session, shopee):
    deal = mk_deal(db_session, shopee, median_30d=None, median_90d=None)
    data = _load(db_session, deal)
    assert data.reference_price is None and data.reference_window_days is None


def test_valid_coupon_shown(db_session, shopee):
    _coupon(db_session, shopee, valid_until=NOW + timedelta(days=1))
    deal = mk_deal(db_session, shopee, coupon_code="TECH10", coupon_price="650.00")
    assert _load(db_session, deal).coupon_code == "TECH10"


@pytest.mark.parametrize(
    "overrides",
    [
        {"valid_until": NOW - timedelta(minutes=1)},
        {"is_public": False},
        {"data_origin": "mock"},
    ],
)
def test_expired_private_or_other_origin_coupon_hidden(db_session, shopee, overrides):
    _coupon(db_session, shopee, **overrides)
    deal = mk_deal(db_session, shopee, coupon_code="TECH10", coupon_price="650.00")
    assert _load(db_session, deal).coupon_code is None
