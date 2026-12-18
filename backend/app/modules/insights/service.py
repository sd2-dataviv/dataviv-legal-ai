"""Team efficiency and the live contract dashboard (INS-01..INS-03). No HTTP here.

Two scopes, one calculation:
- `matters`: every matter the caller can open (or one of them). Partners and admins see everyone's row;
  others see the totals and their own row only.
- `firm`: every matter in the firm and every person, for firm admins only. Counts alone; the contract details
  are in the register, which admins read across the firm (see core/permissions.py). Each view is audited.
"""

import uuid
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit
from app.core.config import get_settings
from app.core.errors import Forbidden
from app.core.models import User
from app.core.permissions import register_roles, require_register_access
from app.core.security import Principal
from app.modules.contracts.dates import IST, contract_state, today
from app.modules.contracts.models import Contract, Deadline
from app.modules.drafts.models import DraftReview
from app.modules.insights.schemas import Insights, Month, PersonStats, Week
from app.modules.matters.models import Matter, MatterMember
from app.modules.workflows.models import Approval

FULL_VIEW_ROLES = frozenset({"partner", "admin"})
STATES = ("active", "expiring", "expired", "check_renewal", "terminated", "no_end_date")
MAX_WEEKS = 13


def _local(t: datetime | None) -> date | None:
    return t.astimezone(IST).date() if t else None


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    return date(d.year + y, m + 1, 1)


def _hours(pairs: list[tuple[datetime, datetime]]) -> float | None:
    if not pairs:
        return None
    return round(sum((b - a).total_seconds() for a, b in pairs) / len(pairs) / 3600, 1)


async def for_matters(db: AsyncSession, p: Principal, matter_id: uuid.UUID | None, days: int) -> Insights:
    if matter_id is not None:
        await require_register_access(db, p, matter_id)
        ids = [matter_id]
    else:
        ids = list(await register_roles(db, p))  # admins: every matter they are not walled from
    people = (
        await db.scalars(select(MatterMember.user_id).where(MatterMember.matter_id.in_(ids)).distinct())
    ).all()
    full = p.role in FULL_VIEW_ROLES
    return await _build(
        db,
        ids,
        list(people) if full else [p.user_id],
        days,
        "matter" if matter_id else "matters",
        limited=not full,
    )


async def for_firm(db: AsyncSession, p: Principal, days: int) -> Insights:
    if not p.is_admin:
        raise Forbidden("Only firm administrators can see the firm overview")
    ids = list((await db.scalars(select(Matter.id).where(Matter.firm_id == p.firm_id))).all())
    people = (
        await db.scalars(
            select(User.id).where(User.firm_id == p.firm_id, User.is_active.is_(True), User.role != "client")
        )
    ).all()
    await audit.record(db, p, "insights.firm_view", "firm", p.firm_id, None, {"days": days})
    return await _build(db, ids, list(people), days, "firm", limited=False)


async def _build(
    db: AsyncSession,
    ids: list[uuid.UUID],
    people: list[uuid.UUID],
    days: int,
    scope: Literal["matter", "matters", "firm"],
    *,
    limited: bool,
) -> Insights:
    now_day = today()
    since = datetime.now(UTC) - timedelta(days=days)
    expiring_days = get_settings().contract_expiring_days

    contracts = (
        await db.execute(
            select(
                Contract.expiry_date,
                Contract.renewal,
                Contract.terminated_on,
                Contract.confirmed_by,
                Contract.confirmed_at,
            ).where(Contract.matter_id.in_(ids), Contract.deleted_at.is_(None))
        )
    ).all()
    deadlines = (
        await db.execute(
            select(
                Deadline.kind,
                Deadline.due_date,
                Deadline.status,
                Deadline.assigned_to,
                Deadline.confirmed_by,
                Deadline.confirmed_at,
                Deadline.closed_by,
                Deadline.closed_at,
                Deadline.created_at,
            ).where(Deadline.matter_id.in_(ids))
        )
    ).all()
    reviews = (
        await db.execute(
            select(
                DraftReview.reviewer_id,
                DraftReview.status,
                DraftReview.decided_by,
                DraftReview.created_at,
                DraftReview.decided_at,
            ).where(DraftReview.matter_id.in_(ids))
        )
    ).all()
    approvals = (
        await db.execute(
            select(Approval.decided_by, Approval.created_at, Approval.decided_at).where(
                Approval.matter_id.in_(ids), Approval.decided_at.is_not(None), Approval.decided_at >= since
            )
        )
    ).all()

    # ------------------------------------------------------------------ contracts
    by_state: Counter[str] = Counter(
        contract_state(c.expiry_date, c.renewal, c.terminated_on, now_day, expiring_days) for c in contracts
    )
    first = now_day.replace(day=1)
    months = [_add_months(first, i) for i in range(12)]
    ending: Counter[date] = Counter(
        c.expiry_date.replace(day=1)
        for c in contracts
        if c.expiry_date and c.terminated_on is None and c.expiry_date >= now_day
    )
    notices: Counter[date] = Counter(
        d.due_date.replace(day=1)
        for d in deadlines
        if d.kind == "renewal_notice" and d.status == "open" and d.due_date >= now_day
    )

    # ------------------------------------------------------------------ deadlines
    open_ = [d for d in deadlines if d.status == "open"]
    done = [d for d in deadlines if d.status == "done" and d.closed_at and d.closed_at >= since]
    on_time = [d for d in done if (_local(d.closed_at) or now_day) <= d.due_date]
    dismissed = sum(1 for d in deadlines if d.status == "dismissed" and d.closed_at and d.closed_at >= since)

    weeks_n = min(MAX_WEEKS, max(1, -(-days // 7)))
    this_week = _monday(now_day)
    starts = [this_week - timedelta(weeks=i) for i in reversed(range(weeks_n))]
    added_w: Counter[date] = Counter(_monday(_local(d.created_at) or now_day) for d in deadlines)
    closed_w: Counter[date] = Counter(_monday(_local(d.closed_at) or now_day) for d in done)
    on_time_w: Counter[date] = Counter(_monday(_local(d.closed_at) or now_day) for d in on_time)

    # ------------------------------------------------------------------ decisions
    decisions: list[tuple[uuid.UUID | None, datetime, datetime]] = [
        (r.decided_by, r.created_at, r.decided_at)
        for r in reviews
        if r.decided_at is not None and r.decided_at >= since
    ] + [(a.decided_by, a.created_at, a.decided_at) for a in approvals]

    # ------------------------------------------------------------------ people
    stats: dict[uuid.UUID, dict[str, Any]] = defaultdict(
        lambda: {
            "open": 0,
            "overdue": 0,
            "closed": 0,
            "on_time": 0,
            "checked": 0,
            "decided": [],
            "waiting": 0,
        }
    )
    for d in open_:
        if d.assigned_to:
            stats[d.assigned_to]["open"] += 1
            stats[d.assigned_to]["overdue"] += d.due_date < now_day
    for d in done:
        if d.closed_by:
            stats[d.closed_by]["closed"] += 1
    for d in on_time:
        if d.closed_by:
            stats[d.closed_by]["on_time"] += 1
    for row in (*deadlines, *contracts):
        if row.confirmed_by and row.confirmed_at and row.confirmed_at >= since:
            stats[row.confirmed_by]["checked"] += 1
    for who, asked, decided in decisions:
        if who:
            stats[who]["decided"].append((asked, decided))
    for r in reviews:
        if r.status == "pending":
            stats[r.reviewer_id]["waiting"] += 1

    users = (
        {u.id: u for u in (await db.scalars(select(User).where(User.id.in_(people)))).all()} if people else {}
    )
    rows = [
        PersonStats(
            user_id=uid,
            name=u.name,
            firm_role=u.role,
            open_assigned=stats[uid]["open"],
            overdue_assigned=stats[uid]["overdue"],
            closed=stats[uid]["closed"],
            closed_on_time=stats[uid]["on_time"],
            checked=stats[uid]["checked"],
            decided=len(stats[uid]["decided"]),
            decision_hours=_hours(stats[uid]["decided"]),
            waiting_on_them=stats[uid]["waiting"],
        )
        for uid, u in users.items()
    ]
    rows.sort(key=lambda r: (-r.overdue_assigned, -r.open_assigned, -r.closed, r.name.lower()))

    return Insights(
        scope=scope,
        days=days,
        today=now_day,
        generated_at=datetime.now(UTC),
        matters=len(ids),
        contracts=len(contracts),
        by_state={s: by_state.get(s, 0) for s in STATES},
        endings=[Month(month=m, contracts_ending=ending[m], notice_days=notices[m]) for m in months],
        open_deadlines=len(open_),
        overdue=sum(1 for d in open_ if d.due_date < now_day),
        next_7=sum(1 for d in open_ if now_day <= d.due_date <= now_day + timedelta(days=7)),
        next_30=sum(1 for d in open_ if now_day <= d.due_date <= now_day + timedelta(days=30)),
        to_check=sum(1 for d in open_ if d.confirmed_by is None),
        overdue_unassigned=sum(1 for d in open_ if d.due_date < now_day and d.assigned_to is None),
        closed=len(done),
        closed_on_time=len(on_time),
        on_time_rate=round(len(on_time) / len(done), 3) if done else None,
        dismissed=dismissed,
        approvals_decided=len(decisions),
        decision_hours=_hours([(a, b) for _, a, b in decisions]),
        weeks=[Week(start=s, added=added_w[s], closed=closed_w[s], on_time=on_time_w[s]) for s in starts],
        people=rows,
        people_limited=limited,
    )
