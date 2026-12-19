"""Reading documents for dates without being asked (gaps A2, C10).

The worker sweeps every minute or so. In each firm with something to read it queues one ordinary deadline-scan
job per matter (the same job "Find contracts and dates" starts) for:
- a contract's own document not read yet, such as the signed copy an envelope brought back; and
- agreements indexed in the last `contracts_auto_read_days` days.

A document is queued once per version: a reading that failed is reported on the matter, not retried for ever.
A matter already being read is left for the next sweep.
"""

import logging
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from sqlalchemy import Select, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit
from app.core.config import get_settings
from app.core.models import Job
from app.db.session import get_engine, tenant_session
from app.modules.contracts.extract import _principal
from app.modules.contracts.models import Contract, DeadlineScan
from app.modules.vault.models import Document

log = logging.getLogger("dataviv.contracts.autoread")

JOB_KIND = "deadline_scan"
READABLE = ("indexed", "partial")
MAX_PER_MATTER = 50


def unread_since(since: datetime) -> "Select[uuid.UUID, uuid.UUID, uuid.UUID]":
    """Documents to read: a contract's own, or an agreement indexed since `since`; current version unread."""
    on_register = select(Contract.id).where(
        Contract.document_id == Document.id, Contract.deleted_at.is_(None)
    )
    return (
        select(Document.id, Document.matter_id, Document.created_by)
        .outerjoin(
            DeadlineScan,
            (DeadlineScan.document_id == Document.id)
            & (DeadlineScan.version_id == Document.current_version_id),
        )
        .where(
            Document.deleted_at.is_(None),
            Document.status.in_(READABLE),
            DeadlineScan.document_id.is_(None),
            or_(on_register.exists(), (Document.doc_type == "agreement") & (Document.updated_at >= since)),
        )
        .order_by(Document.created_at)
    )


async def _busy(db: AsyncSession, matter_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    rows = await db.scalars(
        select(Job.matter_id).where(
            Job.matter_id.in_(matter_ids), Job.kind == JOB_KIND, Job.status.in_(("queued", "running"))
        )
    )
    return {m for m in rows.all() if m is not None}


async def queue_firm(db: AsyncSession, firm_id: uuid.UUID, since: datetime) -> int:
    """Queue reading jobs in one firm. Returns how many documents were queued."""
    rows = (await db.execute(unread_since(since))).all()
    if not rows:
        return 0
    by_matter: dict[uuid.UUID, list[tuple[uuid.UUID, uuid.UUID]]] = defaultdict(list)
    for doc_id, matter_id, uploader in rows:
        by_matter[matter_id].append((doc_id, uploader))
    busy = await _busy(db, list(by_matter))
    queued = 0
    for matter_id, docs in by_matter.items():
        if matter_id in busy:
            continue
        docs = docs[:MAX_PER_MATTER]
        by = docs[0][1]
        job = Job(
            firm_id=firm_id,
            matter_id=matter_id,
            kind=JOB_KIND,
            status="queued",
            total=len(docs),
            done=0,
            created_by=by,
            current_step=f"Waiting to read {len(docs)} new document(s)",
            payload={
                "document_ids": [str(d) for d, _ in docs],
                "as_contracts": None,
                "failed": [],
                "auto": True,
            },
        )
        db.add(job)
        await db.flush()
        await audit.record(
            db,
            await _principal(db, firm_id, by),
            "deadline.auto_scan",
            "matter",
            matter_id,
            matter_id,
            {"job_id": job.id, "documents": len(docs)},
        )
        queued += len(docs)
    return queued


async def sweep(now: datetime | None = None) -> int:
    """One pass over every firm. Returns how many documents were queued."""
    since = (now or datetime.now(UTC)) - timedelta(days=get_settings().contracts_auto_read_days)
    async with get_engine().begin() as conn:
        firms = [
            r[0]
            for r in (
                await conn.execute(text("SELECT firm_id FROM contract_read_firms(:since)"), {"since": since})
            ).all()
        ]
    total = 0
    for firm_id in firms:
        try:
            async with tenant_session(firm_id) as db:
                total += await queue_firm(db, firm_id, since)
        except Exception:
            log.exception("reading new documents for firm %s failed", firm_id)
    return total
