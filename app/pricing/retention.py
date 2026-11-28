"""Retenção por marketplace (`retention_policy`, design §7).

- `raw` (payload bruto) vira SQL NULL após `raw_payload_days`;
- snapshots mais antigos que `snapshot_days` são apagados, **exceto** os referenciados
  por `deal` (FK sem cascade): são a auditoria do que foi curado/publicado;
- marketplace sem política: nada é tocado.

Agregação de longo prazo ainda não existe: o "mínimo histórico" cobre só a janela retida.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

import structlog
from sqlalchemy import delete, exists, null, select, update
from sqlalchemy.orm import Session

from app.catalog.models import Listing
from app.curation.models import Deal
from app.pricing.models import PriceSnapshot, RetentionPolicy

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class RetentionResult:
    raw_cleared: int
    snapshots_deleted: int


def apply_retention(session: Session, *, now: datetime) -> RetentionResult:
    """Aplica todas as políticas. Faz `flush`; o chamador commita."""
    raw_cleared = snapshots_deleted = 0
    for policy in session.scalars(select(RetentionPolicy)):
        listings = select(Listing.id).where(Listing.marketplace_id == policy.marketplace_id)
        cleared = session.execute(
            update(PriceSnapshot)
            .where(
                PriceSnapshot.listing_id.in_(listings),
                PriceSnapshot.observed_at < now - timedelta(days=policy.raw_payload_days),
                PriceSnapshot.raw.is_not(None),
            )
            .values(raw=null())
            .execution_options(synchronize_session=False)
        ).rowcount
        deleted = session.execute(
            delete(PriceSnapshot)
            .where(
                PriceSnapshot.listing_id.in_(listings),
                PriceSnapshot.observed_at < now - timedelta(days=policy.snapshot_days),
                ~exists().where(Deal.snapshot_id == PriceSnapshot.id),
            )
            .execution_options(synchronize_session=False)
        ).rowcount
        raw_cleared += cleared
        snapshots_deleted += deleted
        log.info(
            "retention_applied",
            marketplace_id=policy.marketplace_id,
            raw_cleared=cleared,
            snapshots_deleted=deleted,
        )
    session.flush()
    return RetentionResult(raw_cleared=raw_cleared, snapshots_deleted=snapshots_deleted)
