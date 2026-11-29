"""Kill switch global de publicação (design §5/§9): dupla checagem.

Publicação bloqueada se `Settings.kill_switch` (env `KILL_SWITCH`, exige restart) **ou** a
flag Redis `zapofertas:kill_switch` (liga/desliga na hora) estiver ligada. Redis
indisponível conta como ligado (fail-closed: melhor não publicar que publicar sem freio).

CLI: `uv run python -m app.publishing.killswitch on|off|status [--reason TEXTO]`.
"""

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import structlog
from redis import Redis

from app.core.config import Settings
from app.core.models_base import utcnow

KILL_SWITCH_KEY = "zapofertas:kill_switch"

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class KillSwitchStatus:
    settings_flag: bool
    redis_flag: bool | None  # None = Redis indisponível
    active: bool
    detail: dict[str, Any] | None = None


def set_kill_switch(
    redis: Redis, on: bool, *, reason: str | None = None, now: datetime | None = None
) -> None:
    if on:
        payload = {"on": True, "at": (now or utcnow()).isoformat(), "reason": reason}
        redis.set(KILL_SWITCH_KEY, json.dumps(payload))
    else:
        redis.delete(KILL_SWITCH_KEY)
    log.warning("kill_switch_changed", on=on, reason=reason)


def kill_switch_status(settings: Settings, redis: Redis) -> KillSwitchStatus:
    try:
        raw = redis.get(KILL_SWITCH_KEY)
    except Exception:  # fail-closed: qualquer falha do Redis bloqueia
        log.error("kill_switch_redis_unavailable", exc_info=True)
        return KillSwitchStatus(settings.kill_switch, None, True)
    detail: dict[str, Any] | None = None
    if raw is not None:
        try:
            detail = json.loads(raw)
        except (TypeError, ValueError):
            detail = {"on": True, "raw": str(raw)}
    redis_flag = raw is not None
    return KillSwitchStatus(
        settings.kill_switch, redis_flag, settings.kill_switch or redis_flag, detail
    )


def is_publishing_blocked(settings: Settings, redis: Redis) -> bool:
    return settings.shadow_mode or kill_switch_status(settings, redis).active


def _describe(st: KillSwitchStatus) -> str:
    redis_txt = {None: "INDISPONÍVEL (conta como ligado)", True: "ligado", False: "desligado"}
    lines = [
        f"kill switch: {'ATIVO — publicação bloqueada' if st.active else 'inativo'}",
        f"  KILL_SWITCH (Settings): {'ligado' if st.settings_flag else 'desligado'}",
        f"  Redis {KILL_SWITCH_KEY}: {redis_txt[st.redis_flag]}",
    ]
    if st.detail:
        lines.append(f"  desde {st.detail.get('at')} motivo: {st.detail.get('reason') or '-'}")
    return "\n".join(lines)


def main(
    argv: list[str] | None = None, *, settings: Settings | None = None, redis: Redis | None = None
) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.publishing.killswitch")
    parser.add_argument("action", choices=["on", "off", "status"])
    parser.add_argument("--reason", help="motivo (gravado junto com a flag)")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if settings is None:
        from app.core.config import get_settings

        settings = get_settings()
    if redis is None:
        from app.core.redis import get_redis

        redis = get_redis()

    if args.action in {"on", "off"}:
        try:
            set_kill_switch(redis, args.action == "on", reason=args.reason)
        except Exception as exc:
            print(f"erro: Redis indisponível ({exc.__class__.__name__})", file=sys.stderr)
            return 2
    print(_describe(kill_switch_status(settings, redis)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
