from decimal import Decimal

from sqlalchemy import select

from app.core.config import get_settings
from app.demo.seed_history import main, seed_history
from app.pricing.models import PriceSnapshot
from tests.db.publishing_helpers import NOW, mk_deal


def test_seed_history_refuses_production(capsys):
    settings = get_settings().model_copy(update={"app_env": "production"})
    assert main([], settings=settings) == 2
    assert "local/test" in capsys.readouterr().err


def test_seed_history_marks_synthetic_and_only_mock(db_session, shopee):
    mock = mk_deal(db_session, shopee, origin="mock", status="review")
    real = mk_deal(db_session, shopee, status="review")
    mock.rejection_reasons = real.rejection_reasons = ["insufficient_history"]
    kwargs = dict(listing_ids=None, limit=10, days=20, count=10, markup=Decimal("1.55"), now=NOW)
    assert seed_history(db_session, **kwargs) == [mock.listing_id]
    assert seed_history(db_session, **kwargs) == []
    added = list(db_session.scalars(select(PriceSnapshot).where(PriceSnapshot.observed_at < NOW)))
    assert len(added) == 10
    assert all(
        row.data_origin == row.source == "mock"
        and row.raw == {"synthetic": True, "generated_by": "app.demo.seed_history"}
        and row.listing_id == mock.listing_id
        and row.final_price == Decimal("1085")
        for row in added
    )
