"""Approval of drafts by one or several people, and the firm's approval rules (gap C6; DRF-04, DRF-11).

A request has one or more *groups*, and every group must be satisfied:
- ``chosen``: the approvers the author picked, with "any one of them" or "all of them";
- one group per firm rule that applies to a contract draft (by contract type and/or value), with the rule's
  own "any" or "all" and its approvers: named people and/or everyone in a matter role (lead, partner).

One "request changes" from any approver ends the request. Approvers must be a lead or partner on the matter,
active, never the person asking, and never a paralegal or client (the requirements: paralegals do not approve).
A contract whose value is not given is treated as reaching every value threshold, so leaving it blank never
avoids an approval.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, Forbidden, NotFound, Unprocessable
from app.core.models import User
from app.core.notify import notify
from app.core.permissions import MANAGER_ROLES, user_matter_role
from app.core.security import Principal
from app.db.session import after_rollback
from app.modules.drafts import live
from app.modules.drafts.models import ApprovalRule, Draft, DraftReview, DraftReviewApprover
from app.modules.drafts.schemas import (
    ApprovalGroup,
    ApproverOut,
    DraftDetail,
    Person,
    RequiredApprovers,
    ReviewDecision,
    ReviewOut,
    ReviewRequest,
    RuleIn,
    RuleOut,
)
from app.modules.matters.models import MatterMember

NEVER_APPROVE = frozenset({"paralegal", "client"})  # firm roles that never approve anything
RULE_MANAGERS = frozenset({"partner", "admin"})  # firm roles that set the firm's approval rules
CHOSEN = "chosen"


def _service() -> Any:
    from app.modules.drafts import service  # the service builds on this module; import late to avoid a cycle

    return service


def draft_link(draft: Draft) -> str:
    return f"/matters/{draft.matter_id}/drafts/{draft.id}"


# --------------------------------------------------------------------------- who may approve


async def _why_not(db: AsyncSession, user_id: uuid.UUID, matter_id: uuid.UUID) -> str | None:
    """None if the person may approve drafts on this matter, else the reason in plain words."""
    user = await db.get(User, user_id)
    if user is None:
        return "is not on this matter"
    if not user.is_active:
        return "no longer has an active account"
    if user.role in NEVER_APPROVE:
        return "is a paralegal or client, and they do not approve drafts"
    if await user_matter_role(db, user_id, matter_id) not in MANAGER_ROLES:
        return "is not the matter lead or a partner on this matter"
    return None


async def _in_roles(db: AsyncSession, matter_id: uuid.UUID, roles: list[str]) -> list[uuid.UUID]:
    """Active people with one of these matter roles, not walled and not paralegals or clients."""
    rows = (
        await db.execute(
            select(MatterMember.user_id)
            .join(User, User.id == MatterMember.user_id)
            .where(
                MatterMember.matter_id == matter_id,
                MatterMember.matter_role.in_(roles),
                User.is_active.is_(True),
                User.role.not_in(NEVER_APPROVE),
            )
            .order_by(MatterMember.added_at)
        )
    ).all()
    out = []
    for (uid,) in rows:
        if await user_matter_role(db, uid, matter_id) is not None:  # walls win
            out.append(uid)
    return out


async def _names(db: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    return {r[0]: r[1] for r in (await db.execute(select(User.id, User.name).where(User.id.in_(ids)))).all()}


def _role_words(roles: list[str]) -> str:
    return " or ".join({"lead": "the matter lead", "partner": "a partner"}[r] for r in roles)


async def matching_rules(db: AsyncSession, draft: Draft) -> list[ApprovalRule]:
    if draft.kind != "contract":
        return []
    rules = (
        await db.scalars(
            select(ApprovalRule).where(ApprovalRule.active.is_(True)).order_by(ApprovalRule.created_at)
        )
    ).all()
    kind = (draft.contract_type or "").strip().lower()
    out = []
    for r in rules:
        if r.contract_type and r.contract_type.strip().lower() != kind:
            continue
        if (
            r.min_value is not None
            and draft.contract_value is not None
            and draft.contract_value < r.min_value
        ):
            continue
        out.append(r)
    return out


async def required(
    db: AsyncSession, draft: Draft, requester: uuid.UUID
) -> tuple[list[ApprovalGroup], dict[str, list[uuid.UUID]], list[str]]:
    """The groups the firm's rules add for this draft, their people, and the rules that cannot be met."""
    groups: list[ApprovalGroup] = []
    people: dict[str, list[uuid.UUID]] = {}
    problems: list[str] = []
    rules = await matching_rules(db, draft)
    names = await _names(db, {u for r in rules for u in r.approver_ids})
    for rule in rules:
        key = str(rule.id)
        members: list[uuid.UUID] = []
        known = len(problems)
        for uid in rule.approver_ids:
            if uid == requester:
                if rule.mode == "all":
                    problems.append(
                        f"The rule “{rule.name}” needs you to approve, and nobody approves their own request. "
                        "Ask a colleague to send it for approval."
                    )
                continue
            why = await _why_not(db, uid, draft.matter_id)
            if why:
                problems.append(
                    f"The rule “{rule.name}” needs {names.get(uid, 'a person')} to approve, but they {why}. "
                    "Add them to the matter as lead or partner, or ask an administrator to change the rule."
                )
            else:
                members.append(uid)
        if rule.approver_roles:
            in_role = [
                u for u in await _in_roles(db, draft.matter_id, list(rule.approver_roles)) if u != requester
            ]
            if not in_role:
                problems.append(
                    f"The rule “{rule.name}” needs {_role_words(list(rule.approver_roles))} on this matter to "
                    "approve, and nobody else is in that role. Add one on the People tab."
                )
            members += [u for u in in_role if u not in members]
        if members:
            groups.append(ApprovalGroup(key=key, label=rule.name, mode=cast(Any, rule.mode)))
            people[key] = members
        elif len(problems) == known:  # e.g. the rule names only the person asking: never skip a rule silently
            problems.append(
                f"The rule “{rule.name}” has nobody else on this matter who can approve. Ask a colleague to send "
                "it for approval, or ask an administrator to change the rule."
            )
    return groups, people, problems


async def required_approvers(db: AsyncSession, p: Principal, draft_id: uuid.UUID) -> RequiredApprovers:
    draft, _ = await _service()._draft(db, p, draft_id)
    groups, people, problems = await required(db, draft, p.user_id)
    names = await _names(db, {u for us in people.values() for u in us})
    return RequiredApprovers(
        groups=groups,
        people={k: [Person(id=u, name=names.get(u, "Unknown user")) for u in us] for k, us in people.items()},
        problems=problems,
    )


# --------------------------------------------------------------------------- the request and the decisions


def satisfied(group: ApprovalGroup | dict[str, Any], approvers: list[DraftReviewApprover]) -> bool:
    key = group.key if isinstance(group, ApprovalGroup) else group["key"]
    mode = group.mode if isinstance(group, ApprovalGroup) else group.get("mode", "any")
    members = [a for a in approvers if key in (a.groups or [])]
    approved = [a for a in members if a.status == "approved"]
    if not members:
        return True
    return len(approved) == len(members) if mode == "all" else bool(approved)


async def approvers_of(
    db: AsyncSession, review_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[DraftReviewApprover]]:
    out: dict[uuid.UUID, list[DraftReviewApprover]] = {r: [] for r in review_ids}
    if not review_ids:
        return out
    for a in (
        await db.scalars(select(DraftReviewApprover).where(DraftReviewApprover.review_id.in_(review_ids)))
    ).all():
        out[a.review_id].append(a)
    return out


def review_out(r: DraftReview, approvers: list[DraftReviewApprover], names: Any) -> ReviewOut:
    groups = [
        ApprovalGroup(
            key=g["key"], label=g["label"], mode=g.get("mode", "any"), satisfied=satisfied(g, approvers)
        )
        for g in (r.groups or [])
    ]
    order = {CHOSEN: 0}
    return ReviewOut(
        id=r.id,
        version_no=r.version_no,
        status=cast(Any, r.status),
        requested_by=names(r.requested_by),
        reviewer=names(r.reviewer_id),
        message=r.message,
        decision_note=r.decision_note,
        decided_at=r.decided_at,
        created_at=r.created_at,
        mode=cast(Any, r.mode or "any"),
        approvers=[
            ApproverOut(
                user=names(a.user_id),
                status=cast(Any, a.status),
                note=a.note,
                decided_at=a.decided_at,
                groups=list(a.groups or []),
            )
            for a in sorted(
                approvers, key=lambda a: (min(order.get(g, 1) for g in (a.groups or [""])), str(a.user_id))
            )
        ],
        groups=groups,
        decided_by=names.opt(r.decided_by),
    )


async def request_review(
    db: AsyncSession, p: Principal, draft_id: uuid.UUID, body: ReviewRequest
) -> DraftDetail:
    svc = _service()
    draft, role = await svc._draft(db, p, draft_id, lock=True)
    svc._require_editor(role)
    if draft.status == "in_review":
        raise Conflict("This draft is already waiting for approval")
    chosen = list(dict.fromkeys([*([body.reviewer_id] if body.reviewer_id else []), *body.reviewer_ids]))
    if p.user_id in chosen:
        raise Unprocessable("Choose someone else to approve your draft")
    names = await _names(db, set(chosen))
    for uid in chosen:
        why = await _why_not(db, uid, draft.matter_id)
        if why:
            who = names.get(uid)
            raise Unprocessable(
                f"{who} {why}." if who else "The approver must be the matter lead or a partner on this matter"
            )
    groups, people, problems = await required(db, draft, p.user_id)
    if problems:
        raise Unprocessable(" ".join(problems))
    if chosen:
        groups.insert(0, ApprovalGroup(key=CHOSEN, label="Chosen by the author", mode=body.mode))
        people[CHOSEN] = chosen
    if not groups:
        raise Unprocessable("Choose who should approve this draft")

    room = await live.room_for(db, draft)
    if room is not None:
        # Freeze the shared copy first, so the version sent for approval is exactly what everyone sees.
        was_locked = room.locked
        room.locked = True
        after_rollback(db, lambda: setattr(room, "locked", was_locked))
        current = await svc._version(db, draft, draft.current_version_no)
        if room.value() != current.content:
            contributors = set(room.contributors) or {p.user_id}
            await svc._new_version(db, p, draft, room.value(), "Saved for approval", contributors)
            saved = set(room.contributors)
            room.contributors.clear()
            after_rollback(db, lambda: room.contributors.update(saved))
            room.schedule_persist()
            live.contributors_cleared(db, draft)
    if draft.status == "approved" and draft.approved_version_no == draft.current_version_no:
        raise Conflict(f"Version {draft.current_version_no} is already approved")

    membership: dict[uuid.UUID, list[str]] = {}
    for g in groups:
        for uid in people[g.key]:
            membership.setdefault(uid, []).append(g.key)
    first = next(iter(membership))
    review = DraftReview(
        firm_id=p.firm_id,
        matter_id=draft.matter_id,
        draft_id=draft.id,
        version_no=draft.current_version_no,
        requested_by=p.user_id,
        reviewer_id=first,
        message=(body.message or "").strip() or None,
        mode=body.mode if chosen else "any",
        groups=[{"key": g.key, "label": g.label, "mode": g.mode} for g in groups],
    )
    db.add(review)
    await db.flush()
    for uid, keys in membership.items():
        db.add(
            DraftReviewApprover(
                firm_id=p.firm_id,
                review_id=review.id,
                user_id=uid,
                matter_id=draft.matter_id,
                draft_id=draft.id,
                groups=keys,
            )
        )
    draft.status = "in_review"
    svc._touch(draft, p)
    await db.flush()
    await svc._audit(
        db,
        p,
        "draft.review_request",
        draft,
        {
            "version_no": draft.current_version_no,
            "reviewer_id": str(first),
            "approvers": [str(u) for u in membership],
            "groups": [g.key for g in groups],
        },
    )
    me = (await _names(db, {p.user_id})).get(p.user_id, "A colleague")
    await notify(
        db,
        p.firm_id,
        list(membership),
        "draft.review_requested",
        f"{me} asks you to approve “{draft.title}” (version {draft.current_version_no})",
        review.message,
        draft_link(draft),
    )
    svc._lock_live(db, draft, locked=True, status="in_review")
    svc._changed(db, draft, p, "review")
    return cast(DraftDetail, await svc.detail(db, p, draft_id))


async def _pending(db: AsyncSession, draft: Draft) -> tuple[DraftReview, list[DraftReviewApprover]]:
    review = await db.scalar(
        select(DraftReview).where(DraftReview.draft_id == draft.id, DraftReview.status == "pending")
    )
    if review is None:
        raise Conflict("Nothing is waiting for approval on this draft")
    return review, (await approvers_of(db, [review.id]))[review.id]


def _close(approvers: list[DraftReviewApprover], status: str, now: datetime) -> list[uuid.UUID]:
    """Everyone who had not decided is no longer needed (or the request was withdrawn); returns who they were."""
    left = [a for a in approvers if a.status == "pending"]
    for a in left:
        a.status, a.decided_at = status, now
    return [a.user_id for a in left]


async def decide(db: AsyncSession, p: Principal, draft_id: uuid.UUID, body: ReviewDecision) -> DraftDetail:
    svc = _service()
    draft, role = await svc._draft(db, p, draft_id, lock=True)
    review, approvers = await _pending(db, draft)
    mine = next((a for a in approvers if a.user_id == p.user_id), None)
    if mine is None:
        pending = [a.user_id for a in approvers if a.status == "pending"]
        names = await _names(db, set(pending))
        listed = ", ".join(names.get(u, "the approver") for u in pending) or "the approvers"
        raise Forbidden(f"Only {listed} can decide on this request")
    if mine.status != "pending":
        raise Conflict("You have already decided on this request")
    if p.role in NEVER_APPROVE:
        raise Forbidden("Paralegals and clients cannot approve drafts")
    if role not in MANAGER_ROLES:
        raise Forbidden("You are no longer the lead or a partner on this matter")
    note = (body.note or "").strip() or None
    if body.decision == "request_changes" and not note:
        raise Unprocessable("Say what needs to change")
    now = datetime.now(UTC)
    mine.decided_at, mine.note = now, note
    me = (await _names(db, {p.user_id})).get(p.user_id, "The approver")
    link = draft_link(draft)
    if body.decision == "request_changes":
        mine.status = "changes_requested"
        _close(approvers, "not_needed", now)
        review.status = draft.status = "changes_requested"
        review.decided_by, review.decided_at, review.decision_note = p.user_id, now, note
        action = "draft.changes_requested"
        await notify(
            db,
            p.firm_id,
            [review.requested_by],
            "draft.changes_requested",
            f"{me} asks for changes to “{draft.title}” (version {review.version_no})",
            note,
            link,
        )
    else:
        mine.status = "approved"
        done = all(satisfied(g, approvers) for g in (review.groups or []))
        if done:
            _close(approvers, "not_needed", now)
            review.status = draft.status = "approved"
            review.decided_by, review.decided_at, review.decision_note = p.user_id, now, note
            draft.approved_version_no, draft.approved_by, draft.approved_at = (
                review.version_no,
                p.user_id,
                now,
            )
            action = "draft.approve"
            await notify(
                db,
                p.firm_id,
                [review.requested_by],
                "draft.approved",
                f"“{draft.title}” version {review.version_no} is approved",
                f"Approved by {me}." + (f" Note: {note}" if note else ""),
                link,
            )
        else:
            action = "draft.approver_approved"  # more approvals are still needed
    svc._touch(draft, p)
    await db.flush()
    await svc._audit(db, p, action, draft, {"version_no": review.version_no, "note": note})
    if review.status != "pending":
        svc._lock_live(db, draft, locked=False, status=draft.status)
    svc._changed(db, draft, p, "review")
    return cast(DraftDetail, await svc.detail(db, p, draft_id))


async def withdraw(db: AsyncSession, p: Principal, draft_id: uuid.UUID) -> DraftDetail:
    svc = _service()
    draft, _ = await svc._draft(db, p, draft_id, lock=True)
    review, approvers = await _pending(db, draft)
    if p.user_id != review.requested_by and p.user_id not in {a.user_id for a in approvers}:
        raise Forbidden("Only the person who asked for approval, or an approver, can withdraw it")
    now = datetime.now(UTC)
    review.status = "withdrawn"
    review.decided_by, review.decided_at = p.user_id, now
    waiting = _close(approvers, "withdrawn", now)
    draft.status = "approved" if draft.approved_version_no == draft.current_version_no else "draft"
    svc._touch(draft, p)
    await db.flush()
    await svc._audit(db, p, "draft.review_withdrawn", draft, {"version_no": review.version_no})
    me = (await _names(db, {p.user_id})).get(p.user_id, "A colleague")
    await notify(
        db,
        p.firm_id,
        [u for u in waiting if u != p.user_id],
        "draft.review_withdrawn",
        f"{me} withdrew the approval request for “{draft.title}”",
        None,
        draft_link(draft),
        email=False,
    )
    svc._lock_live(db, draft, locked=False, status=draft.status)
    svc._changed(db, draft, p, "review")
    return cast(DraftDetail, await svc.detail(db, p, draft_id))


# --------------------------------------------------------------------------- waiting for me


@dataclass(frozen=True, slots=True)
class Waiting:
    draft_id: uuid.UUID
    matter_id: uuid.UUID
    title: str
    version_no: int
    message: str | None
    requested_by: uuid.UUID
    requested_by_name: str
    requested_at: datetime


async def waiting_for(db: AsyncSession, p: Principal, allowed: set[uuid.UUID]) -> list[Waiting]:
    """Drafts whose pending request still needs *my* decision, in the matters I can open."""
    if not allowed:
        return []
    rows = (
        await db.execute(
            select(Draft, DraftReview)
            .join(DraftReview, (DraftReview.draft_id == Draft.id) & (DraftReview.status == "pending"))
            .join(
                DraftReviewApprover,
                (DraftReviewApprover.review_id == DraftReview.id)
                & (DraftReviewApprover.user_id == p.user_id)
                & (DraftReviewApprover.status == "pending"),
            )
            .where(Draft.matter_id.in_(allowed))
            .order_by(DraftReview.created_at)
        )
    ).all()
    names = await _names(db, {r.requested_by for _, r in rows})
    return [
        Waiting(
            d.id,
            d.matter_id,
            d.title,
            r.version_no,
            r.message,
            r.requested_by,
            names.get(r.requested_by, ""),
            r.created_at,
        )
        for d, r in rows
    ]


# --------------------------------------------------------------------------- the firm's rules


def _rule_manager(p: Principal) -> None:
    if p.role not in RULE_MANAGERS:
        raise Forbidden("Only partners and administrators can change the firm's approval rules")


async def _rule_out(db: AsyncSession, rules: list[ApprovalRule]) -> list[RuleOut]:
    names = await _names(db, {u for r in rules for u in [*r.approver_ids, r.updated_by]})
    return [
        RuleOut(
            id=r.id,
            name=r.name,
            contract_type=r.contract_type,
            min_value=r.min_value,
            approver_roles=cast(Any, list(r.approver_roles or [])),
            approver_ids=list(r.approver_ids or []),
            mode=cast(Any, r.mode),
            active=r.active,
            approvers=[Person(id=u, name=names.get(u, "Unknown user")) for u in r.approver_ids or []],
            updated_by=Person(id=r.updated_by, name=names.get(r.updated_by, "Unknown user")),
            updated_at=r.updated_at,
        )
        for r in rules
    ]


async def list_rules(db: AsyncSession, p: Principal) -> list[RuleOut]:
    if p.role == "client":
        raise Forbidden("Client users cannot see the firm's approval rules")
    rules = list((await db.scalars(select(ApprovalRule).order_by(ApprovalRule.created_at))).all())
    return await _rule_out(db, rules)


async def _check_rule(db: AsyncSession, body: RuleIn) -> None:
    if not body.approver_roles and not body.approver_ids:
        raise Unprocessable("Say who must approve: a role on the matter, named people, or both")
    if body.approver_ids:
        found = {
            u.id: u for u in (await db.scalars(select(User).where(User.id.in_(body.approver_ids)))).all()
        }
        for uid in body.approver_ids:
            u = found.get(uid)
            if u is None or not u.is_active:
                raise Unprocessable("Every approver must be an active member of the firm")
            if u.role in NEVER_APPROVE:
                raise Unprocessable(f"{u.name} is a paralegal or client, and they do not approve drafts")


def _clean(body: RuleIn) -> dict[str, Any]:
    return {
        "name": body.name.strip(),
        "contract_type": (body.contract_type or "").strip() or None,
        "min_value": body.min_value,
        "approver_roles": list(dict.fromkeys(body.approver_roles)),
        "approver_ids": list(dict.fromkeys(body.approver_ids)),
        "mode": body.mode,
        "active": body.active,
    }


async def create_rule(db: AsyncSession, p: Principal, body: RuleIn) -> RuleOut:
    _rule_manager(p)
    await _check_rule(db, body)
    rule = ApprovalRule(firm_id=p.firm_id, created_by=p.user_id, updated_by=p.user_id, **_clean(body))
    db.add(rule)
    await db.flush()
    await db.refresh(rule)
    await _audit_rule(db, p, "approval_rule.create", rule)
    return (await _rule_out(db, [rule]))[0]


async def _rule(db: AsyncSession, rule_id: uuid.UUID) -> ApprovalRule:
    rule = await db.get(ApprovalRule, rule_id)
    if rule is None:
        raise NotFound("Approval rule not found")
    return rule


async def update_rule(db: AsyncSession, p: Principal, rule_id: uuid.UUID, body: RuleIn) -> RuleOut:
    _rule_manager(p)
    rule = await _rule(db, rule_id)
    await _check_rule(db, body)
    for k, v in _clean(body).items():
        setattr(rule, k, v)
    rule.updated_by, rule.updated_at = p.user_id, func.clock_timestamp()
    await db.flush()
    await db.refresh(rule)
    await _audit_rule(db, p, "approval_rule.update", rule)
    return (await _rule_out(db, [rule]))[0]


async def delete_rule(db: AsyncSession, p: Principal, rule_id: uuid.UUID) -> None:
    _rule_manager(p)
    rule = await _rule(db, rule_id)
    await _audit_rule(db, p, "approval_rule.delete", rule)
    await db.delete(rule)
    await db.flush()


async def _audit_rule(db: AsyncSession, p: Principal, action: str, rule: ApprovalRule) -> None:
    from app.core import audit

    value: Decimal | None = rule.min_value
    await audit.record(
        db,
        p,
        action,
        "approval_rule",
        rule.id,
        None,
        {
            "name": rule.name,
            "contract_type": rule.contract_type,
            "min_value": str(value) if value is not None else None,
            "roles": list(rule.approver_roles or []),
            "approvers": [str(u) for u in rule.approver_ids or []],
            "mode": rule.mode,
            "active": rule.active,
        },
    )
