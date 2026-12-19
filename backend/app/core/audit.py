"""Append-only, hash-chained audit trail (FND-05).

Each firm has its own chain: hash = sha256(prev_hash + canonical JSON of the event).
A per-firm advisory lock serialises appends so the chain never forks.

Hash versions (audit_events.hash_version, migration 0019):
  1  the event without its time (every event written before 0019)
  2  the event and its time (created_at), so moving an event in time also breaks the chain
verify_chain checks each event with its own version, so chains that span both still verify.

Repeated views: a screen that refreshes itself (e.g. the firm overview every 30 seconds) would add an event on
every refresh. Callers pass ``dedupe_minutes`` to record such a view once per person, action and object within
that many minutes; the earlier event is returned instead of a new one.
"""

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.models import AuditEvent
from app.core.security import Principal

GENESIS = "0" * 64
HASH_VERSION = 2  # the version new events are written with


def _digest(prev_hash: str, payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256((prev_hash + canonical).encode()).hexdigest()


def _when(at: datetime) -> str:
    """The event time as hashed: UTC, to the microsecond (what PostgreSQL keeps)."""
    return at.astimezone(UTC).isoformat(timespec="microseconds")


def _payload(e: AuditEvent) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "firm_id": str(e.firm_id),
        "actor_id": str(e.actor_id) if e.actor_id else None,
        "action": e.action,
        "object_type": e.object_type,
        "object_id": e.object_id,
        "matter_id": str(e.matter_id) if e.matter_id else None,
        "detail": e.detail,
    }
    if (e.hash_version or 1) >= 2:
        payload["created_at"] = _when(e.created_at)
    return payload


async def _recent(
    db: AsyncSession,
    principal: Principal,
    action: str,
    object_type: str,
    object_id: str | None,
    matter_id: uuid.UUID | None,
    minutes: int,
) -> AuditEvent | None:
    """The same person's event for the same action on the same object within the last `minutes`, if any."""
    since = datetime.now(UTC) - timedelta(minutes=minutes)
    q = select(AuditEvent).where(
        AuditEvent.firm_id == principal.firm_id,
        AuditEvent.actor_id == principal.user_id,
        AuditEvent.action == action,
        AuditEvent.object_type == object_type,
        AuditEvent.created_at >= since,
    )
    q = q.where(AuditEvent.object_id.is_(None) if object_id is None else AuditEvent.object_id == object_id)
    q = q.where(AuditEvent.matter_id.is_(None) if matter_id is None else AuditEvent.matter_id == matter_id)
    return await db.scalar(q.order_by(AuditEvent.id.desc()).limit(1))


async def record(
    db: AsyncSession,
    principal: Principal,
    action: str,
    object_type: str,
    object_id: str | uuid.UUID | None = None,
    matter_id: uuid.UUID | None = None,
    detail: dict[str, Any] | None = None,
    *,
    dedupe_minutes: int | None = None,
) -> AuditEvent:
    """Append one event to the firm's chain.

    dedupe_minutes: for views that repeat (a screen refreshing itself). If the same person recorded the same
    action on the same object (object_type, object_id, matter_id) within this many minutes, nothing is added
    and that earlier event is returned. Leave it out for anything that changes data: every change is recorded.
    """
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"audit:{principal.firm_id}"})
    oid = str(object_id) if object_id else None
    if dedupe_minutes is not None and dedupe_minutes > 0:
        earlier = await _recent(db, principal, action, object_type, oid, matter_id, dedupe_minutes)
        if earlier is not None:
            return earlier
    prev = await db.scalar(
        select(AuditEvent.hash)
        .where(AuditEvent.firm_id == principal.firm_id)
        .order_by(AuditEvent.id.desc())
        .limit(1)
    )
    event = AuditEvent(
        firm_id=principal.firm_id,
        actor_id=principal.user_id,
        action=action,
        object_type=object_type,
        object_id=oid,
        matter_id=matter_id,
        # normalise to JSON-safe values so the stored JSONB hashes identically when re-read
        detail=json.loads(json.dumps(detail or {}, default=str)),
        prev_hash=prev or GENESIS,
        hash="",
        hash_version=HASH_VERSION,
        # set here, not by the database, because the hash covers it (taken after the lock: times rise with ids)
        created_at=datetime.now(UTC),
    )
    event.hash = _digest(event.prev_hash, _payload(event))
    db.add(event)
    await db.flush()
    return event


async def record_isolated(
    principal: Principal,
    action: str,
    object_type: str,
    object_id: str | uuid.UUID | None = None,
    matter_id: uuid.UUID | None = None,
    detail: dict[str, Any] | None = None,
    *,
    dedupe_minutes: int | None = None,
) -> None:
    """Record in its own transaction, so the event survives when the request's transaction rolls
    back (used for access denials, which raise right after recording)."""
    from app.db.session import tenant_session  # local import avoids a cycle at module load

    async with tenant_session(principal.firm_id) as s:
        await record(
            s, principal, action, object_type, object_id, matter_id, detail, dedupe_minutes=dedupe_minutes
        )


async def verify_chain(db: AsyncSession, firm_id: uuid.UUID) -> bool:
    """Recompute the firm's chain; False if any event was altered, removed, reordered or moved in time
    (time is covered from hash version 2)."""
    return (await check_chain(db, firm_id))[0]


async def check_chain(db: AsyncSession, firm_id: uuid.UUID) -> tuple[bool, int, int | None]:
    """(intact, events checked, id of the first event that does not match or None)."""
    events = await db.stream_scalars(
        select(AuditEvent)
        .where(AuditEvent.firm_id == firm_id)
        .order_by(AuditEvent.id)
        .execution_options(yield_per=1000)
    )
    prev = GENESIS
    n = 0
    async for e in events:
        n += 1
        if e.prev_hash != prev or e.hash != _digest(prev, _payload(e)):
            return False, n, e.id
        prev = e.hash
    return True, n, None
