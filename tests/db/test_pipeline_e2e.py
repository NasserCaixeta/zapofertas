from datetime import timedelta
from pathlib import Path

from sqlalchemy import select

from app.catalog.seed import seed
from app.connectors.mock import ShopeeMock
from app.curation.config import load_scoring_config
from app.curation.service import CurationContext
from app.demo.seed_history import DEFAULT_MARKUP, seed_history
from app.discovery.service import discover_all
from app.pricing.final_price import PricingConfig
from app.publishing.channels import ensure_dry_run_channel
from app.publishing.config import load_publishing_config
from app.publishing.dispatcher import dispatch
from app.publishing.message import FOOTER_LINES
from app.publishing.models import Publication
from app.publishing.outbox import enqueue
from app.publishing.publishers import build_publisher_registry
from tests.db.publishing_helpers import NOW


def test_pipeline_e2e_dry_run(db_session, session_factory, base_env):
    from app.core.config import Settings

    seed(db_session, Path("config/categories.yaml"))
    registry = {"shopee": ShopeeMock()}
    context = CurationContext(config=load_scoring_config(), app_env="test")
    pricing = PricingConfig.from_settings(Settings())

    def discover(now):
        return discover_all(
            session_factory, registry, pricing=pricing, limit=50, curation=context, now=lambda: now
        )

    first = discover(NOW)
    assert sum(row.decisions.get("review", 0) for row in first) > 0
    assert sum(row.decisions.get("approved", 0) for row in first) == 0
    assert seed_history(
        db_session,
        listing_ids=None,
        limit=50,
        days=21,
        count=12,
        markup=DEFAULT_MARKUP,
        now=NOW,
    )
    now = NOW + timedelta(minutes=1)
    second = discover(now)
    assert sum(row.decisions.get("approved", 0) for row in second) > 0

    ensure_dry_run_channel(db_session)
    cfg = load_publishing_config()
    queued = enqueue(session_factory, registry=registry, cfg=cfg, blocked=False, now=now)
    assert queued.created > 0

    publishers = build_publisher_registry()

    def deliver():
        return dispatch(
            session_factory,
            publishers=publishers,
            cfg=cfg,
            dry_run=True,
            is_blocked=lambda: False,
            now=lambda: now,
        )

    assert deliver().sent == queued.created
    stored = list(db_session.scalars(select(Publication)))
    assert len(stored) == queued.created
    assert all(pub.status == "sent" and pub.dry_run for pub in stored)
    assert all(pub.deal.status == "published" and pub.deal.data_origin == "mock" for pub in stored)
    assert all(pub.message.endswith(FOOTER_LINES[-1]) for pub in stored)
    assert enqueue(session_factory, registry=registry, cfg=cfg, blocked=False, now=now).created == 0
    assert deliver().sent == 0
