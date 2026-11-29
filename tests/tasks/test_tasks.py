"""Tasks Celery finas: lock, delegação aos serviços e agenda do Beat (sem banco)."""

from contextlib import contextmanager
from datetime import timedelta

import fakeredis
import pytest
from celery.schedules import crontab

from app.catalog.seed import CategorySpec
from app.connectors.mock import AmazonMock, ShopeeMock
from app.connectors.registry import NotImplementedConnector
from app.curation.config import load_scoring_config
from app.curation.service import CurationContext
from app.discovery.service import RunSummary
from app.tasks import TaskDeps
from app.tasks import discovery as discovery_tasks
from app.tasks import maintenance as maintenance_tasks
from app.tasks.schedule import build_beat_schedule

GPU = CategorySpec(slug="placas-de-video", name="Placas de vídeo")


class _Session:
    def __init__(self):
        self.commits = 0

    def commit(self):
        self.commits += 1


SESSIONS: list[_Session] = []


@contextmanager
def _session():
    session = _Session()
    SESSIONS.append(session)
    yield session


@pytest.fixture
def fake_deps(monkeypatch, base_env):
    from app.core.config import Settings

    deps = TaskDeps(
        settings=Settings(),
        session_factory=_session,
        registry={
            "shopee": ShopeeMock(),
            "amazon": AmazonMock(),
            "aliexpress": NotImplementedConnector("aliexpress"),
        },
        redis=fakeredis.FakeRedis(),
        pricing=None,
        curation=CurationContext(config=load_scoring_config(), app_env="test"),
    )
    monkeypatch.setattr(discovery_tasks, "deps", lambda: deps)
    monkeypatch.setattr(maintenance_tasks, "deps", lambda: deps)
    monkeypatch.setattr(discovery_tasks, "active_categories", lambda _s: [GPU])
    return deps


def test_category_task_calls_service(fake_deps, monkeypatch):
    calls = []

    def fake_discover(session_factory, connector, category, *, pricing, limit, curation):
        assert curation is fake_deps.curation
        calls.append((connector.marketplace, category.slug, limit))
        return RunSummary("shopee", category.slug, "discover", 7, "succeeded", 5, 5, 0)

    monkeypatch.setattr(discovery_tasks, "discover_category", fake_discover)
    result = discovery_tasks.discover_category_task.run("shopee", "placas-de-video")
    assert calls == [("shopee", "placas-de-video", 50)]
    assert result["status"] == "succeeded" and result["run_id"] == 7
    assert not fake_deps.redis.exists("lock:discover:shopee:placas-de-video")


def test_category_task_skips_when_locked(fake_deps, monkeypatch):
    monkeypatch.setattr(
        discovery_tasks, "discover_category", lambda *a, **k: pytest.fail("não deveria rodar")
    )
    fake_deps.redis.set("lock:discover:shopee:placas-de-video", "outro-worker")
    result = discovery_tasks.discover_category_task.run("shopee", "placas-de-video")
    assert result["status"] == "locked"


@pytest.mark.parametrize(
    ("marketplace", "slug"), [("mercadolivre", "placas-de-video"), ("shopee", "inexistente")]
)
def test_category_task_skips_unknown_marketplace_or_category(fake_deps, marketplace, slug):
    assert discovery_tasks.discover_category_task.run(marketplace, slug)["status"] == "skipped"


def test_dispatch_fans_out_per_marketplace_and_category(fake_deps, monkeypatch):
    sent = []

    class _Fake:
        @staticmethod
        def apply_async(args, expires):
            sent.append((tuple(args), expires))

    monkeypatch.setattr(discovery_tasks, "discover_category_task", _Fake)
    assert discovery_tasks.dispatch.run() == 2
    assert sorted(a for a, _ in sent) == [
        ("amazon", "placas-de-video"),
        ("shopee", "placas-de-video"),
    ]  # aliexpress (sem capacidade de discover) não recebe task
    assert all(e == 30 * 60 for _, e in sent)


def test_watchlist_task_uses_lock(fake_deps, monkeypatch):
    def fake_refresh(*_a, curation, **_k):
        assert curation is fake_deps.curation
        return [RunSummary("shopee", None, "watchlist", 1, "succeeded", 1)]

    monkeypatch.setattr(discovery_tasks, "refresh_watchlist", fake_refresh)
    assert discovery_tasks.refresh_watchlist_task.run()[0]["kind"] == "watchlist"
    fake_deps.redis.set("lock:watchlist", "x")
    assert discovery_tasks.refresh_watchlist_task.run() == [{"status": "locked"}]


def test_retention_task_commits(fake_deps, monkeypatch):
    from app.pricing.retention import RetentionResult

    used = []

    def fake_apply(session, *, now):
        used.append(session)
        assert session.commits == 0  # o commit vem depois da retenção
        return RetentionResult(3, 2)

    monkeypatch.setattr(maintenance_tasks, "apply_retention", fake_apply)
    assert maintenance_tasks.retention.run() == {"raw_cleared": 3, "snapshots_deleted": 2}
    assert len(used) == 1 and used[0].commits == 1


def test_beat_schedule_uses_settings(base_env, monkeypatch):
    from app.core.config import Settings

    schedule = build_beat_schedule(Settings())
    assert schedule["discovery-dispatch"]["task"] == "discovery.dispatch"
    assert schedule["discovery-dispatch"]["schedule"] == timedelta(minutes=30)
    assert schedule["watchlist-refresh"]["schedule"] == timedelta(minutes=120)
    assert schedule["retention-daily"]["schedule"] == crontab(hour=4, minute=0)
    monkeypatch.setenv("DISCOVERY_INTERVAL_MINUTES", "10")
    monkeypatch.setenv("RETENTION_HOUR_UTC", "6")
    schedule = build_beat_schedule(Settings())
    assert schedule["discovery-dispatch"]["schedule"] == timedelta(minutes=10)
    assert schedule["retention-daily"]["schedule"] == crontab(hour=6, minute=0)


def test_worker_registers_tasks_and_schedule(base_env):
    from app.core.config import get_settings

    get_settings.cache_clear()
    from app.worker import celery_app

    celery_app.loader.import_default_modules()
    assert {
        "discovery.dispatch",
        "discovery.category",
        "discovery.watchlist",
        "maintenance.retention",
        "publishing.enqueue",
        "publishing.dispatch",
        "publishing.reap",
    } <= set(celery_app.tasks)
    assert "discovery-dispatch" in celery_app.conf.beat_schedule
    get_settings.cache_clear()


def test_watchlist_lock_ttl_setting(fake_deps, monkeypatch):
    seen = {}

    @contextmanager
    def spy_lock(redis, key, ttl_s):
        seen[key] = ttl_s
        yield True

    monkeypatch.setattr(discovery_tasks, "redis_lock", spy_lock)
    monkeypatch.setattr(discovery_tasks, "refresh_watchlist", lambda *a, **k: [])
    discovery_tasks.refresh_watchlist_task.run()
    assert seen == {"lock:watchlist": fake_deps.settings.watchlist_lock_ttl_s}
    assert fake_deps.settings.watchlist_lock_ttl_s == 3600


def test_soft_time_limits_below_lock_ttls(base_env):
    from app.core.config import Settings
    from app.tasks.maintenance import RETENTION_LOCK_TTL_S
    from app.tasks.schedule import build_task_annotations

    s = Settings()
    ann = build_task_annotations(s)
    for name, ttl in [
        ("discovery.category", s.discovery_lock_ttl_s),
        ("discovery.watchlist", s.watchlist_lock_ttl_s),
        ("maintenance.retention", RETENTION_LOCK_TTL_S),
    ]:
        assert ann[name]["soft_time_limit"] < ann[name]["time_limit"] < ttl


def test_worker_applies_time_limits(base_env):
    from app.core.config import get_settings

    get_settings.cache_clear()
    from app.worker import celery_app

    celery_app.loader.import_default_modules()
    task = celery_app.tasks["discovery.category"]
    assert task.soft_time_limit is not None and task.soft_time_limit < 900
    get_settings.cache_clear()
