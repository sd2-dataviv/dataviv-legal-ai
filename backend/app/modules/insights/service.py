"""Team efficiency and the live contract dashboard (INS-01..INS-03). No HTTP here.

Two scopes, one calculation:
- `matters`: every matter the caller can open (or one of them), plus contracts shared with them. Partners and
  admins see everyone's row; others see the totals and their own row only.
- `firm`: every matter in the firm and every person, for firm admins only. Counts alone; the contract details
  are in the register, which admins read across the firm (see core/permissions.py). Each view is audited.

Only contract work is counted (gap B6): deadlines of contracts (and contract-type dates such as payments and
obligations), contract drafts' approvals and contract workflows' approvals. A hearing or a filing is not.
Closures are contracts signed, renewed or ended (gap A4); a contract confirmed counts once as checked, not
once more for each of its own deadlines (gap B5); a deadline still overdue counts against the on-time rate
(gap B7).
"""

import uuid
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit
from app.core.config import get_settings
from app.core.errors import Forbidden
from app.core.models import User
from app.core.permissions import register_roles, require_register_access
from app.core.security import Principal
from app.modules.contracts import lifecycle
from app.modules.contracts.dates import IST, contract_state, today
from app.modules.contracts.models import Contract, ContractEvent, Deadline
from app.modules.contracts.service import shares_for
from app.modules.contracts.sync import ends_on
from app.modules.drafts.models import Draft, DraftReview, DraftReviewApprover
from app.modules.insights.schemas import Bucket, Insights, Month, PersonStats, Week
from app.modules.matters.models import Matter, MatterMember
from app.modules.workflows.models import Approval, WorkflowRun

FULL_VIEW_ROLES = frozenset({"partner", "admin"})
STATES = ("pending", "active", "expiring", "expired", "check_renewal", "terminated", "no_end_date")
STAGES = ("drafting", "in_review", "approved", "out_for_signature", "signed")
CONTRACT_KINDS = ("expiry", "renewal_notice", "payment", "obligation")
CLOSURES = ("signed", "renewed", "terminated")
TYPE_LABEL = {
    "nda": "NDA",
    "services": "Services",
    "employment": "Employment",
    "lease": "Lease",
    "supply": "Supply",
    "licence": "Licence",
    "purchase": "Purchase",
    "loan": "Loan",
    "partnership": "Partnership",
    "other": "Other",
    "": "Type not stated",
}
MAX_WEEKS = 13
TOP = 12
VIEW_DEDUPE_MINUTES = (
    30  # an overview left open refreshes every 30 s: one audit entry per half hour (gap C28)
)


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
        shared: list[uuid.UUID] = []
    else:
        roles = await register_roles(db, p)  # admins: every matter they are not walled from
        ids = list(roles)
        shared = list(await shares_for(db, p, roles))  # gap B10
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
        shared=shared,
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
    await audit.record(
        db,
        p,
        "insights.firm_view",
        "firm",
        p.firm_id,
        None,
        {"days": days},
        dedupe_minutes=VIEW_DEDUPE_MINUTES,
    )
    return await _build(db, ids, list(people), days, "firm", limited=False)


def _bucket(key: str, label: str, rows: list[tuple[Contract, str]], now: date, expiring_days: int) -> Bucket:
    amounts: dict[str, float] = defaultdict(float)
    soon = 0
    for c, _ in rows:
        if c.amount is not None:
            amounts[c.currency or "INR"] += float(c.amount)
        end = ends_on(c)
        if end is not None and now <= end and (end - now).days <= expiring_days:
            soon += 1
    return Bucket(
        key=key,
        label=label,
        contracts=len(rows),
        ending_soon=soon,
        amounts={k: round(v, 2) for k, v in amounts.items()},
    )


def _top(
    groups: dict[str, list[tuple[Contract, str]]], label: dict[str, str], now: date, days: int
) -> list[Bucket]:
    ranked = sorted(groups.items(), key=lambda kv: (-len(kv[1]), label.get(kv[0], kv[0]).lower()))
    return [_bucket(k, label.get(k, k) or "Not stated", v, now, days) for k, v in ranked[:TOP]]


async def _build(
    db: AsyncSession,
    ids: list[uuid.UUID],
    people: list[uuid.UUID],
    days: int,
    scope: Literal["matter", "matters", "firm"],
    *,
    limited: bool,
    shared: list[uuid.UUID] | None = None,
) -> Insights:
    now_day = today()
    since = datetime.now(UTC) - timedelta(days=days)
    since_day = now_day - timedelta(days=days)
    expiring_days = get_settings().contract_expiring_days
    shared = shared or []

    in_scope_contract = (
        or_(Contract.matter_id.in_(ids), Contract.id.in_(shared)) if shared else Contract.matter_id.in_(ids)
    )
    contract_rows = (
        await db.execute(
            select(Contract, Matter.client_name)
            .join(Matter, Matter.id == Contract.matter_id)
            .where(in_scope_contract, Contract.deleted_at.is_(None))
        )
    ).all()
    contracts = [r[0] for r in contract_rows]
    client_of = {r[0].id: r[1] for r in contract_rows}
    stage = await lifecycle.stages(db, contracts)
    contract_ids = [c.id for c in contracts]

    in_scope_deadline = (
        or_(Deadline.matter_id.in_(ids), Deadline.contract_id.in_(shared))
        if shared
        else Deadline.matter_id.in_(ids)
    )
    deadlines = [
        d
        for d in (
            await db.execute(
                select(
                    Deadline.kind,
                    Deadline.due_date,
                    Deadline.status,
                    Deadline.source,
                    Deadline.contract_id,
                    Deadline.assigned_to,
                    Deadline.confirmed_by,
                    Deadline.confirmed_at,
                    Deadline.closed_by,
                    Deadline.closed_at,
                    Deadline.created_at,
                ).where(in_scope_deadline)
            )
        ).all()
        if d.contract_id is not None or d.kind in CONTRACT_KINDS  # contract work only (gap B6)
    ]
    events = (
        (
            await db.execute(
                select(
                    ContractEvent.kind, ContractEvent.by_user, ContractEvent.on_date, ContractEvent.created_at
                ).where(
                    ContractEvent.contract_id.in_(contract_ids),
                    ContractEvent.kind.in_(CLOSURES),
                    ContractEvent.created_at >= since,
                )
            )
        ).all()
        if contract_ids
        else []
    )
    contract_drafts = select(Draft.id).where(
        or_(
            Draft.kind == "contract",
            Draft.id.in_(select(Contract.draft_id).where(Contract.draft_id.is_not(None))),
        )
    )
    # Each approver of a contract draft's review request (gap C6: one request may have several)
    reviews = (
        await db.execute(
            select(
                DraftReviewApprover.user_id,
                DraftReviewApprover.status,
                DraftReview.status.label("review_status"),
                DraftReview.created_at,
                DraftReviewApprover.decided_at,
            )
            .join(DraftReview, DraftReview.id == DraftReviewApprover.review_id)
            .where(DraftReviewApprover.matter_id.in_(ids), DraftReviewApprover.draft_id.in_(contract_drafts))
        )
    ).all()
    approvals = (
        await db.execute(
            select(Approval.decided_by, Approval.created_at, Approval.decided_at)
            .join(WorkflowRun, WorkflowRun.id == Approval.run_id)
            .where(
                Approval.matter_id.in_(ids),
                Approval.decided_at.is_not(None),
                Approval.decided_at >= since,
                WorkflowRun.slug.icontains("contract"),
            )
        )
    ).all()

    # ------------------------------------------------------------------ contracts
    states = {
        c.id: contract_state(c.expiry_date, c.renewal, c.terminated_on, now_day, expiring_days, stage[c.id])
        for c in contracts
    }
    by_state: Counter[str] = Counter(states.values())
    by_stage: Counter[str] = Counter(stage.values())
    first = now_day.replace(day=1)
    months = [_add_months(first, i) for i in range(12)]
    ending: Counter[date] = Counter(
        end.replace(day=1)
        for c in contracts
        if stage[c.id] == "signed" and (end := ends_on(c)) is not None and end >= now_day
    )
    notices: Counter[date] = Counter(
        d.due_date.replace(day=1)
        for d in deadlines
        if d.kind == "renewal_notice" and d.status == "open" and d.due_date >= now_day
    )
    live = [
        (c, client_of[c.id])
        for c in contracts
        if stage[c.id] == "signed" and states[c.id] not in ("expired", "terminated")
    ]
    by_type: dict[str, list[tuple[Contract, str]]] = defaultdict(list)
    by_owner: dict[str, list[tuple[Contract, str]]] = defaultdict(list)
    by_client: dict[str, list[tuple[Contract, str]]] = defaultdict(list)
    for c, client in live:
        by_type[c.contract_type or ""].append((c, client))
        by_owner[str(c.owner_id) if c.owner_id else ""].append((c, client))
        by_client[client or ""].append((c, client))
    owner_ids = [uuid.UUID(k) for k in by_owner if k]
    owner_names = (
        {str(u.id): u.name for u in (await db.scalars(select(User).where(User.id.in_(owner_ids)))).all()}
        if owner_ids
        else {}
    )
    amounts: dict[str, float] = defaultdict(float)
    for c, _ in live:
        if c.amount is not None:
            amounts[c.currency or "INR"] += float(c.amount)

    # Ended: terminated in the period, or reached their end in the period without renewal
    ended_by_date = sum(
        1
        for c in contracts
        if stage[c.id] == "signed"
        and c.terminated_on is None
        and c.expiry_date is not None
        and since_day <= c.expiry_date < now_day
        and c.renewal != "auto"
    )
    signed = sum(1 for e in events if e.kind == "signed")
    renewed = sum(1 for e in events if e.kind == "renewed")
    terminated = sum(1 for e in events if e.kind == "terminated")

    # ------------------------------------------------------------------ deadlines
    open_ = [d for d in deadlines if d.status == "open"]
    overdue = [d for d in open_ if d.due_date < now_day]
    done = [d for d in deadlines if d.status == "done" and d.closed_at and d.closed_at >= since]
    on_time = [d for d in done if (_local(d.closed_at) or now_day) <= d.due_date]
    dismissed = sum(1 for d in deadlines if d.status == "dismissed" and d.closed_at and d.closed_at >= since)
    measured = len(done) + len(overdue)

    weeks_n = min(MAX_WEEKS, max(1, -(-days // 7)))
    this_week = _monday(now_day)
    starts = [this_week - timedelta(weeks=i) for i in reversed(range(weeks_n))]
    added_w: Counter[date] = Counter(_monday(_local(d.created_at) or now_day) for d in deadlines)
    closed_w: Counter[date] = Counter(_monday(_local(d.closed_at) or now_day) for d in done)
    on_time_w: Counter[date] = Counter(_monday(_local(d.closed_at) or now_day) for d in on_time)
    contracts_w: Counter[date] = Counter(_monday(_local(e.created_at) or now_day) for e in events)

    # ------------------------------------------------------------------ decisions
    decisions: list[tuple[uuid.UUID | None, datetime, datetime]] = [
        (r.user_id, r.created_at, r.decided_at)
        for r in reviews
        if r.decided_at is not None
        and r.decided_at >= since
        and r.status in ("approved", "changes_requested")
    ] + [(a.decided_by, a.created_at, a.decided_at) for a in approvals]

    # ------------------------------------------------------------------ people
    stats: dict[uuid.UUID, dict[str, Any]] = defaultdict(
        lambda: {
            "open": 0,
            "overdue": 0,
            "contracts": 0,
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
    for e in events:
        if e.by_user:
            stats[e.by_user]["contracts"] += 1
    # A contract's own dates are confirmed with it: count the contract once, not again per date (gap B5)
    checked_rows: list[Any] = [*(d for d in deadlines if d.source != "contract"), *contracts]
    for row in checked_rows:
        if row.confirmed_by and row.confirmed_at and row.confirmed_at >= since:
            stats[row.confirmed_by]["checked"] += 1
    for who, asked, decided in decisions:
        if who:
            stats[who]["decided"].append((asked, decided))
    for r in reviews:
        if r.status == "pending" and r.review_status == "pending":
            stats[r.user_id]["waiting"] += 1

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
            contracts_closed=stats[uid]["contracts"],
            closed=stats[uid]["closed"],
            closed_on_time=stats[uid]["on_time"],
            checked=stats[uid]["checked"],
            decided=len(stats[uid]["decided"]),
            decision_hours=_hours(stats[uid]["decided"]),
            waiting_on_them=stats[uid]["waiting"],
        )
        for uid, u in users.items()
    ]
    rows.sort(
        key=lambda r: (
            -r.overdue_assigned,
            -r.open_assigned,
            -(r.contracts_closed + r.closed),
            r.name.lower(),
        )
    )

    return Insights(
        scope=scope,
        days=days,
        today=now_day,
        generated_at=datetime.now(UTC),
        matters=len(ids),
        contracts=len(contracts),
        by_state={s: by_state.get(s, 0) for s in STATES},
        by_stage={s: by_stage.get(s, 0) for s in STAGES},
        by_type=_top(by_type, TYPE_LABEL, now_day, expiring_days),
        by_owner=_top(by_owner, {**owner_names, "": "No owner"}, now_day, expiring_days),
        by_client=_top(by_client, {"": "Client not stated"}, now_day, expiring_days),
        amounts={k: round(v, 2) for k, v in amounts.items()},
        shared_contracts=sum(1 for c in contracts if c.id in set(shared) and c.matter_id not in set(ids)),
        endings=[Month(month=m, contracts_ending=ending[m], notice_days=notices[m]) for m in months],
        open_deadlines=len(open_),
        overdue=len(overdue),
        next_7=sum(1 for d in open_ if now_day <= d.due_date <= now_day + timedelta(days=7)),
        next_30=sum(1 for d in open_ if now_day <= d.due_date <= now_day + timedelta(days=30)),
        to_check=sum(1 for d in open_ if d.confirmed_by is None),
        overdue_unassigned=sum(1 for d in overdue if d.assigned_to is None),
        contracts_signed=signed,
        contracts_renewed=renewed,
        contracts_ended=terminated + ended_by_date,
        contracts_closed=signed + renewed + terminated + ended_by_date,
        closed=len(done),
        closed_on_time=len(on_time),
        late=len(overdue),
        on_time_rate=round(len(on_time) / measured, 3) if measured else None,
        dismissed=dismissed,
        approvals_decided=len(decisions),
        decision_hours=_hours([(a, b) for _, a, b in decisions]),
        weeks=[
            Week(
                start=s,
                added=added_w[s],
                closed=closed_w[s],
                on_time=on_time_w[s],
                contracts_closed=contracts_w[s],
            )
            for s in starts
        ],
        people=rows,
        people_limited=limited,
    )
