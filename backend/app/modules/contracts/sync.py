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
    """Last day to give notice. A contract that says it does not renew needs none; not known = it might.
    A contract already terminated needs none either: it ends on its termination date whatever happens."""
    if c.renewal == "none" or c.terminated_on is not None:
        return None
    return notice_deadline(c.expiry_date, c.notice_count, c.notice_unit)


def ends_on(c: Contract) -> date | None:
    """The day it really ends: the day a person terminated it from, or else its end date."""
    return c.terminated_on if c.terminated_on is not None else c.expiry_date


def _wanted(c: Contract, now: date) -> dict[str, date | None]:
    """The two dates a contract keeps as deadlines, or None where there is nothing left to be reminded of."""
    none: dict[str, date | None] = {"expiry": None, "renewal_notice": None}
    if c.deleted_at is not None or c.stage != "signed":
        return none  # unsigned: its dates are not binding yet
    if c.terminated_on is not None and c.terminated_on <= now:
        return none  # terminated: over
    end = ends_on(c)
    if end is None or end < now:
        return none  # ended: its state says so; no reminder can help now
    # Still running. A notice date already gone stays due: it shows as overdue (an auto-renewal is near; gap B4)
    return {"expiry": end, "renewal_notice": needed_notice(c)}


async def sync_contract_deadlines(db: AsyncSession, c: Contract, user_id: uuid.UUID) -> None:
    """Keep the contract's open deadlines on its dates. A deadline someone closed is never reopened or moved:
    a new date (a renewal) gets a new deadline, so the record of who did what before stays (gap B1)."""
    rows = list(
        (
            await db.scalars(
                select(Deadline)
                .where(Deadline.contract_id == c.id, Deadline.source == "contract")
                .order_by(Deadline.created_at)
            )
        ).all()
    )
    now, stamp = today(), datetime.now(UTC)
    for kind, due in _wanted(c, now).items():
        mine = [r for r in rows if r.kind == kind]
        row = next((r for r in mine if r.status == "open"), None)
        if due is None:
            if row is not None:
                row.status, row.closed_by, row.closed_at = "dismissed", None, stamp
                row.updated_at = stamp
            continue
        if row is None:
            same = [r for r in mine if r.due_date == due]
            if any(r.closed_by is not None for r in same):
                continue  # a person already marked this very date done or dismissed it
            row = next((r for r in reversed(same) if r.closed_by is None), None)
            if row is not None:  # closed by the system, e.g. a termination entered by mistake was removed
                row.status, row.closed_at = "open", None
            else:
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
        elif row.due_date != due:  # corrected before anyone acted on it: move it
            row.due_date = due
        early = kind == "expiry" and c.terminated_on is not None and due == c.terminated_on
        if kind == "expiry":
            row.title = (f"{c.title} ends (terminated)" if early else f"{c.title} ends")[:300]
        else:
            row.title = f"Last day to give notice: {c.title}"[:300]
        row.document_id = c.document_id
        row.confirmed_by, row.confirmed_at = c.confirmed_by, c.confirmed_at
        row.updated_at = stamp
        if early:  # a date a person typed: the quote behind the end date says something else
            row.quote = row.chunk_id = row.page_from = row.page_to = row.flag = None
            row.verified = None
        else:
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
