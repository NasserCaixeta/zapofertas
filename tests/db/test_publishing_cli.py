from fakeredis import FakeRedis
from sqlalchemy import func, select

from app.connectors.mock import ShopeeMock
from app.publishing import preview, run
from app.publishing.channels import ensure_dry_run_channel
from app.publishing.models import Publication
from tests.db.publishing_helpers import NOW, mk_deal


def test_seed_channel_idempotent(db_session):
    channel = ensure_dry_run_channel(db_session)
    channel.paused = True
    assert ensure_dry_run_channel(db_session).id == channel.id
    assert channel.paused


def test_preview_and_run(db_session, session_factory, shopee, monkeypatch, capsys):
    mk_deal(db_session, shopee, origin="mock")
    ensure_dry_run_channel(db_session)
    monkeypatch.setattr(preview, "utcnow", lambda: NOW)
    monkeypatch.setattr(run, "utcnow", lambda: NOW)
    kwargs = {
        "session_factory": session_factory,
        "registry": {"shopee": ShopeeMock()},
        "redis": FakeRedis(),
    }

    assert preview.main([], **kwargs) == 0
    assert "Publicidade" in capsys.readouterr().out
    assert db_session.scalar(select(func.count()).select_from(Publication)) == 0

    assert run.main(["--once"], **kwargs) == 0
    assert run.main(["--once"], **kwargs) == 0
    pubs = list(db_session.scalars(select(Publication)))
    assert len(pubs) == 1
    assert pubs[0].status == "sent"
    assert pubs[0].dry_run
    assert preview.main(["--sent", "1"], **kwargs) == 0
    assert pubs[0].message in capsys.readouterr().out


def test_preview_omits_discount_when_applied_coupon_is_unavailable(
    db_session, session_factory, shopee, monkeypatch, capsys
):
    mk_deal(db_session, shopee, origin="mock", coupon_code="EXPIRED", coupon_price="600.00")
    ensure_dry_run_channel(db_session)
    monkeypatch.setattr(preview, "utcnow", lambda: NOW)
    assert (
        preview.main(
            [],
            session_factory=session_factory,
            registry={"shopee": ShopeeMock()},
            redis=FakeRedis(),
        )
        == 0
    )
    output = capsys.readouterr().out
    assert "cupom indisponível" in output
    assert "Publicidade" not in output


def test_shadow_blocks_publication_even_with_dry_run_off(
    db_session, session_factory, shopee, base_env, monkeypatch
):
    from app.core.config import Settings

    mk_deal(db_session, shopee, origin="mock")
    ensure_dry_run_channel(db_session)
    monkeypatch.setattr(run, "utcnow", lambda: NOW)
    assert (
        run.main(
            ["--once"],
            session_factory=session_factory,
            registry={"shopee": ShopeeMock()},
            redis=FakeRedis(),
            settings=Settings(shadow_mode=True, dry_run=False),
        )
        == 0
    )
    assert db_session.scalar(select(func.count()).select_from(Publication)) == 0
