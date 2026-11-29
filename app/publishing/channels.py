"""Provisiona o canal local ou cadastra um destino real autorizado."""

import argparse
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.db import get_sessionmaker
from app.publishing.models import Channel


def _insert_channel(
    session: Session,
    *,
    channel_type: str,
    external_id: str,
    name: str,
    daily_limit: int,
    min_interval_s: int,
) -> Channel:
    session.execute(
        insert(Channel)
        .values(
            type=channel_type,
            external_id=external_id,
            name=name,
            authorized=True,
            daily_limit=daily_limit,
            min_interval_s=min_interval_s,
            active_hours={},
        )
        .on_conflict_do_nothing(index_elements=[Channel.type, Channel.external_id])
    )
    return session.scalars(
        select(Channel).where(Channel.type == channel_type, Channel.external_id == external_id)
    ).one()


def ensure_dry_run_channel(session: Session) -> Channel:
    return _insert_channel(
        session,
        channel_type="dry_run",
        external_id="local",
        name="Simulação local",
        daily_limit=100,
        min_interval_s=0,
    )


def main(
    argv: list[str] | None = None,
    *,
    session_factory: Callable[[], Session] | None = None,
    settings: Settings | None = None,
) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.publishing.channels")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("seed-dry-run")
    register = actions.add_parser("register", help="cadastra um destino autorizado")
    register.add_argument("type", choices=("telegram_channel", "whatsapp_group"))
    register.add_argument("external_id")
    register.add_argument("name")
    register.add_argument("--daily-limit", type=int, default=10)
    register.add_argument("--min-interval-s", type=int, default=300)
    args = parser.parse_args(argv)

    if args.action == "register":
        settings = settings if settings is not None else get_settings()
        ids = (
            settings.telegram_channel_ids
            if args.type == "telegram_channel"
            else settings.waha_group_ids
        )
        if args.external_id not in ids:
            parser.error("destino ausente da lista permitida na configuração")
        if not args.daily_limit >= 1 or not args.min_interval_s >= 0:
            parser.error("use daily-limit positivo e min-interval-s não negativo")
        if not args.name.strip() or len(args.name) > 200:
            parser.error("use um nome entre 1 e 200 caracteres")

    factory = session_factory if session_factory is not None else get_sessionmaker()
    with factory() as session:
        if args.action == "seed-dry-run":
            channel = ensure_dry_run_channel(session)
        else:
            channel = _insert_channel(
                session,
                channel_type=args.type,
                external_id=args.external_id,
                name=args.name,
                daily_limit=args.daily_limit,
                min_interval_s=args.min_interval_s,
            )
        channel_id, channel_type = channel.id, channel.type
        session.commit()
    print(f"Canal {channel_type} pronto (id={channel_id}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
