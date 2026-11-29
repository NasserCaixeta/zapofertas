from datetime import timedelta
from types import SimpleNamespace

import fakeredis

from app.core.config import Settings
from app.tasks import publishing
from app.tasks.schedule import build_beat_schedule, build_task_annotations


def test_publishing_schedule_and_lock_limits(base_env):
    settings = Settings()
    schedule = build_beat_schedule(settings)
    limits = build_task_annotations(settings)

    for name, interval in (("enqueue", 300), ("dispatch", 30), ("reap", 300)):
        task_name = f"publishing.{name}"
        assert schedule[f"publishing-{name}"] == {
            "task": task_name,
            "schedule": timedelta(seconds=interval),
            "options": {"expires": interval},
        }
        assert limits[task_name]["time_limit"] < publishing.LOCK_TTLS[name]


def test_enqueue_task_passes_kill_switch_and_respects_lock(base_env, monkeypatch):
    redis = fakeredis.FakeRedis()
    d = SimpleNamespace(
        redis=redis, settings=Settings(kill_switch=True), session_factory=object(), registry={}
    )
    monkeypatch.setattr(publishing, "deps", lambda: d)

    def enqueue(factory, *, registry, cfg, blocked, now):
        assert factory is d.session_factory and registry is d.registry
        assert cfg.rules.enqueue_batch_size > 0 and blocked and now.tzinfo is not None
        return SimpleNamespace(as_dict=lambda: {"created": 0})

    monkeypatch.setattr(publishing, "enqueue", enqueue)
    assert publishing.enqueue_task.run() == {"created": 0}
    redis.set("lock:publishing:enqueue", "other")
    assert publishing.enqueue_task.run() == {"status": "locked"}


def test_dispatch_and_reap_delegate(base_env, monkeypatch):
    d = SimpleNamespace(redis=fakeredis.FakeRedis(), settings=Settings(), session_factory=object())
    monkeypatch.setattr(publishing, "deps", lambda: d)

    def dispatch(factory, *, publishers, cfg, dry_run, is_blocked):
        assert factory is d.session_factory and dry_run and not is_blocked()
        assert publishers.resolve("telegram_channel", dry_run=True).is_dry_run
        return SimpleNamespace(as_dict=lambda: {"sent": 1})

    monkeypatch.setattr(publishing, "dispatch", dispatch)
    monkeypatch.setattr(publishing, "reap", lambda factory, *, cfg, now: 2)
    assert publishing.dispatch_task.run() == {"sent": 1}
    assert publishing.reap_task.run() == {"reaped": 2}
