"""Keeps a contract's own two deadlines, its end date and last day to give notice, in step with it (CTR-03)."""

import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.contracts.dates import notice_deadline, today
from app.modules.contracts.models import Contract, Deadline
from app.modules.vault.models import Chunk

# How long before the date a deadline starts to stand out (and its calendar alarm goes off)
REMIND_DAYS = {
    "expiry": 60,
    "renewal_notice": 30,
    "limitation": 30,
    "payment": 7,
    "obligation": 7,
    "hearing": 7,
    "filing": 7,
    "reply": 7,
    "other": 7,
}


def needed_notice(c: Contract) -> date | None:
    """Last day to give notice. A contract that says it does not renew needs none; not known = it might."""
    return None if c.renewal == "none" else notice_deadline(c.expiry_date, c.notice_count, c.notice_unit)


async def sync_contract_deadlines(db: AsyncSession, c: Contract, user_id: uuid.UUID) -> None:
    rows = {
        d.kind: d
        for d in (
            await db.scalars(
                select(Deadline).where(Deadline.contract_id == c.id, Deadline.source == "contract")
            )
        ).all()
    }
    over = c.deleted_at is not None or c.terminated_on is not None
    wanted = {"expiry": None if over else c.expiry_date, "renewal_notice": None if over else needed_notice(c)}
    now, stamp = today(), datetime.now(UTC)
    for kind, due in wanted.items():
        row = rows.get(kind)
        if due is None:
            if row is not None and row.status == "open":
                row.status, row.closed_by, row.closed_at = "dismissed", None, stamp
            continue
        if row is None:
            if due < now:
                continue  # an old contract: its state says expired, there is nothing left to be reminded of
            row = Deadline(
                firm_id=c.firm_id,
                matter_id=c.matter_id,
                contract_id=c.id,
                source="contract",
                kind=kind,
                due_date=due,
                status="open",
                remind_days=REMIND_DAYS[kind],
                created_by=user_id,
            )
            db.add(row)
        elif (
            row.due_date != due
        ):  # renewed or corrected: a new date is a new deadline, even if the old was done
            row.due_date = due
            row.status, row.closed_by = "open" if due >= now else "dismissed", None
            row.closed_at = None if due >= now else stamp
        elif row.status == "dismissed" and row.closed_by is None and due >= now:
            row.status, row.closed_at = "open", None  # e.g. a termination entered by mistake was removed
        row.title = (f"{c.title} ends" if kind == "expiry" else f"Last day to give notice: {c.title}")[:300]
        row.document_id = c.document_id
        row.confirmed_by, row.confirmed_at = c.confirmed_by, c.confirmed_at
        row.updated_at = stamp
        await _copy_evidence(db, c, row)
    await db.flush()


async def _copy_evidence(db: AsyncSession, c: Contract, row: Deadline) -> None:
    evidence = c.evidence or {}
    proof: dict[str, Any] = evidence.get("expiry_date" if row.kind == "expiry" else "notice") or {}
    if proof.get("edited"):  # a person's value: the quote was about the model's
        proof = {}
    chunk_id = uuid.UUID(proof["chunk_id"]) if proof.get("chunk_id") else None
    if chunk_id is not None and await db.get(Chunk, chunk_id) is None:
        chunk_id = None  # the document was replaced since; its passages are new
    row.quote, row.chunk_id = proof.get("quote"), chunk_id
    row.page_from, row.page_to = proof.get("page_from"), proof.get("page_to")
    row.verified, row.flag = proof.get("verified"), proof.get("flag")
    if row.kind == "renewal_notice":  # only as sound as the end date it is counted back from
        end = evidence.get("expiry_date") or {}
        if not end.get("edited") and end.get("flag"):
            row.verified, row.flag = False, f"Counted back from an end date to check. {end['flag']}"
