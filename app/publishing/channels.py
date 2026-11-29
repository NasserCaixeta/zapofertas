"""Provisiona o canal local usado na demonstração."""

import argparse
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.db import get_sessionmaker
from app.publishing.models import Channel


def ensure_dry_run_channel(session: Session) -> Channel:
    session.execute(
        insert(Channel)
        .values(
            type="dry_run",
            external_id="local",
            name="Simulação local",
            authorized=True,
            daily_limit=100,
            min_interval_s=0,
            active_hours={},
        )
        .on_conflict_do_nothing(index_elements=[Channel.type, Channel.external_id])
    )
    return session.scalars(
        select(Channel).where(Channel.type == "dry_run", Channel.external_id == "local")
    ).one()


def main(
    argv: list[str] | None = None, *, session_factory: Callable[[], Session] | None = None
) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.publishing.channels")
    parser.add_argument("action", choices=["seed-dry-run"])
    parser.parse_args(argv)
    factory = session_factory if session_factory is not None else get_sessionmaker()
    with factory() as session:
        channel_id = ensure_dry_run_channel(session).id
        session.commit()
    print(f"Canal dry_run local pronto (id={channel_id}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
