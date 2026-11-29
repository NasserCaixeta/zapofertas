"""Mostra o plano do enfileiramento, publicações na fila ou mensagens enviadas."""

import argparse
import sys
from collections.abc import Callable, Mapping

from pydantic import ValidationError
from redis import Redis
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.connectors.base import MarketplaceConnector
from app.connectors.registry import build_registry
from app.core.config import Settings, get_settings
from app.core.db import get_sessionmaker
from app.core.models_base import utcnow
from app.core.redis import get_redis
from app.curation.models import Deal
from app.publishing.config import PublishingConfig, PublishingConfigError, load_publishing_config
from app.publishing.killswitch import kill_switch_status
from app.publishing.message import applied_coupon_is_valid, load_message_data, render_message
from app.publishing.models import Publication
from app.publishing.outbox import enqueue
from app.publishing.rules import QUEUED_STATUSES


def main(
    argv: list[str] | None = None,
    *,
    session_factory: Callable[[], Session] | None = None,
    registry: Mapping[str, MarketplaceConnector] | None = None,
    settings: Settings | None = None,
    cfg: PublishingConfig | None = None,
    redis: Redis | None = None,
) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.publishing.preview", description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--pending", action="store_true", help="mostra a fila atual")
    group.add_argument("--sent", type=int, metavar="N", help="mostra as N últimas mensagens")
    args = parser.parse_args(argv)
    if args.sent is not None and args.sent <= 0:
        parser.error("--sent exige um número positivo")
    try:
        settings = settings if settings is not None else get_settings()
        cfg = cfg if cfg is not None else load_publishing_config(settings.publishing_config_path)
    except (ValidationError, PublishingConfigError):
        print("Erro na configuração de publicação.", file=sys.stderr)
        return 2

    factory = session_factory if session_factory is not None else get_sessionmaker()
    redis = redis if redis is not None else get_redis()
    kill_switch = kill_switch_status(settings, redis).active
    blocked = settings.shadow_mode or kill_switch
    print(
        f"DRY_RUN={settings.dry_run} | SHADOW_MODE={settings.shadow_mode} "
        f"| kill switch {'ATIVO' if kill_switch else 'inativo'}"
    )
    if args.pending or args.sent is not None:
        with factory() as session:
            if args.pending:
                pending = select(Publication).where(Publication.status.in_(QUEUED_STATUSES))
                for pub in session.scalars(
                    pending.order_by(Publication.scheduled_at, Publication.id)
                ):
                    print(
                        f"publicação={pub.id} canal={pub.channel_id} deal={pub.deal_id} "
                        f"status={pub.status} tentativas={pub.attempts} "
                        f"agendada={pub.scheduled_at.isoformat()}"
                    )
            else:
                sent = (
                    select(Publication)
                    .where(Publication.status == "sent")
                    .order_by(Publication.sent_at.desc().nulls_last(), Publication.id.desc())
                    .limit(args.sent)
                )
                for pub in session.scalars(sent):
                    print(f"\npublicação={pub.id} canal={pub.channel_id} dry_run={pub.dry_run}")
                    print(pub.message or "(mensagem indisponível)")
        return 0

    registry = registry if registry is not None else build_registry(settings)
    now = utcnow()
    report = enqueue(factory, registry=registry, cfg=cfg, blocked=blocked, now=now, plan=True)
    with factory() as session:
        for item in report.planned:
            deal = session.get(Deal, item.deal_id)
            if deal is None or not applied_coupon_is_valid(
                session, snapshot=deal.snapshot, listing=deal.listing, now=now
            ):
                print(f"deal={item.deal_id} omitido: oferta ou cupom indisponível")
                continue
            data = load_message_data(
                session, deal_id=item.deal_id, affiliate_url=item.affiliate_url, now=now
            )
            print(f"\ncanal={item.channel_id} ({item.channel_type}) deal={item.deal_id}")
            print(render_message(data, cfg.template_for(item.channel_type)).text)
    print(f"Planejadas={len(report.planned)} erros={report.errors} puladas={dict(report.skipped)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
