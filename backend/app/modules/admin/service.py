"""Firm administration (gap C15): people and their firm roles, matters and walls, the audit log, and where the
deployment runs things. Firm admins only. Admins still get no access to matter content from here: they see
matter titles, members and walls (as on the contract register), never documents, drafts or answers.

Firm roles. With platform sign-in, the account's role in our database is the one used on every request, so a
change here takes effect at once. The exception is anyone named in DATAVIV_PLATFORM_ROLES: the deployment puts
that role back at each sign-in, so it is shown as fixed and can only be changed in the deployment settings.
"""

import csv
import io
import ipaddress
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, time, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import Select, and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core import audit, mail
from app.core.config import get_settings, parse_platform_roles
from app.core.errors import Conflict, Forbidden, NotFound
from app.core.models import AuditEvent, User
from app.core.permissions import MANAGER_ROLES, NO_MATTER_ROLES, NON_APPROVER_ROLES
from app.core.security import Principal
from app.modules.admin.schemas import (
    AdminMatter,
    AdminUser,
    AdminUserUpdate,
    AdminWall,
    AIPlace,
    AuditCheck,
    AuditFacets,
    AuditFilters,
    AuditPage,
    AuditRow,
    Deployment,
    FixedRole,
)
from app.modules.matters.models import EthicalWall, Matter, MatterMember

INDIA = timezone(timedelta(hours=5, minutes=30))
# Viewing the audit log is itself recorded, once per admin per this many minutes
AUDIT_VIEW_DEDUPE_MINUTES = 30
EXPORT_LIMIT = 10_000


def require_admin(p: Principal) -> None:
    if not p.is_admin:
        raise Forbidden("Only firm admins can do this")


# --------------------------------------------------------------------------- people


def _fixed_roles() -> dict[str, str]:
    return parse_platform_roles(get_settings().platform_roles)


async def list_users(db: AsyncSession, p: Principal) -> list[AdminUser]:
    require_admin(p)
    fixed = _fixed_roles()
    members = (
        select(
            MatterMember.user_id,
            func.count().label("matters"),
            func.count().filter(MatterMember.matter_role.in_(MANAGER_ROLES)).label("leads"),
        )
        .group_by(MatterMember.user_id)
        .subquery()
    )
    seen = (
        select(AuditEvent.actor_id, func.max(AuditEvent.created_at).label("last"))
        .where(AuditEvent.firm_id == p.firm_id)
        .group_by(AuditEvent.actor_id)
        .subquery()
    )
    rows = await db.execute(
        select(User, members.c.matters, members.c.leads, seen.c.last)
        .outerjoin(members, members.c.user_id == User.id)
        .outerjoin(seen, seen.c.actor_id == User.id)
        .order_by(User.is_active.desc(), User.name)
    )
    return [
        AdminUser(
            id=u.id,
            name=u.name,
            email=u.email,
            role=u.role,
            is_active=u.is_active,
            platform_linked=u.platform_id is not None,
            role_fixed=u.email.lower() in fixed,
            matters=n or 0,
            leads=leads or 0,
            created_at=u.created_at,
            last_active_at=last,
        )
        for u, n, leads, last in rows.all()
    ]


async def _one_user(db: AsyncSession, p: Principal, user_id: uuid.UUID) -> AdminUser:
    for u in await list_users(db, p):
        if u.id == user_id:
            return u
    raise NotFound("User not found")  # pragma: no cover - checked by the caller


async def _other_active_admins(db: AsyncSession, user_id: uuid.UUID) -> int:
    n = await db.scalar(
        select(func.count())
        .select_from(User)
        .where(User.role == "admin", User.is_active.is_(True), User.id != user_id)
    )
    return int(n or 0)


async def _titles(db: AsyncSession, q: Select[Any]) -> list[str]:
    return [str(t) for t in (await db.scalars(q.limit(4))).all()]


def _listing(titles: Sequence[str]) -> str:
    shown = ", ".join(f"“{t}”" for t in titles[:3])
    return shown + (" and others" if len(titles) > 3 else "")


async def update_user(db: AsyncSession, p: Principal, user_id: uuid.UUID, body: AdminUserUpdate) -> AdminUser:
    require_admin(p)
    user = await db.get(User, user_id, with_for_update=True)
    if user is None:
        raise NotFound("User not found")
    if user.id == p.user_id and (
        (body.role is not None and body.role != user.role) or body.is_active is False
    ):
        raise Conflict("You cannot change your own role or switch off your own account. Ask another admin.")

    if body.role is not None and body.role != user.role:
        if user.email.lower() in _fixed_roles():
            raise Conflict(
                f"{user.name}'s role is set in the deployment settings (DATAVIV_PLATFORM_ROLES) and is put back "
                "at every sign-in. Change it there."
            )
        if user.role == "admin" and user.is_active and await _other_active_admins(db, user.id) == 0:
            raise Conflict("The firm needs at least one admin. Make someone else admin first.")
        on_matters = (
            select(Matter.title)
            .join(MatterMember, MatterMember.matter_id == Matter.id)
            .where(MatterMember.user_id == user.id)
            .order_by(Matter.title)
        )
        if body.role in NO_MATTER_ROLES:
            titles = await _titles(db, on_matters)
            if titles:
                raise Conflict(
                    f"{user.name} is a member of {_listing(titles)}. Take them off those matters first: "
                    "clients cannot be matter members."
                )
        if body.role in NON_APPROVER_ROLES:
            titles = await _titles(db, on_matters.where(MatterMember.matter_role.in_(MANAGER_ROLES)))
            if titles:
                raise Conflict(
                    f"{user.name} is lead or partner on {_listing(titles)}. Change their role on those matters "
                    f"first: a {body.role} does not approve work."
                )
        before = user.role
        user.role = body.role
        await db.flush()
        await audit.record(
            db, p, "user.role_change", "user", user.id, detail={"from": before, "to": body.role}
        )

    if body.is_active is not None and body.is_active != user.is_active:
        if not body.is_active and user.role == "admin" and await _other_active_admins(db, user.id) == 0:
            raise Conflict("The firm needs at least one active admin.")
        user.is_active = body.is_active
        await db.flush()
        action = "user.reactivate" if body.is_active else "user.deactivate"
        await audit.record(db, p, action, "user", user.id, detail={"email": user.email})

    return await _one_user(db, p, user.id)


# --------------------------------------------------------------------------- matters and walls


async def list_matters(db: AsyncSession, p: Principal) -> list[AdminMatter]:
    """Every matter in the firm with its leads, member count and walls (no content)."""
    require_admin(p)
    matters = (await db.scalars(select(Matter).order_by(Matter.status, Matter.created_at.desc()))).all()
    members = await db.execute(
        select(MatterMember.matter_id, MatterMember.matter_role, User.name).join(
            User, User.id == MatterMember.user_id
        )
    )
    leads: dict[uuid.UUID, list[str]] = {}
    counts: dict[uuid.UUID, int] = {}
    for mid, role, name in members.all():
        counts[mid] = counts.get(mid, 0) + 1
        if role == "lead":
            leads.setdefault(mid, []).append(name)
    raiser = aliased(User)
    walled = await db.execute(
        select(EthicalWall, User.name, raiser.name)
        .join(User, User.id == EthicalWall.user_id)
        .join(raiser, raiser.id == EthicalWall.created_by)
        .order_by(EthicalWall.created_at)
    )
    walls: dict[uuid.UUID, list[AdminWall]] = {}
    for w, name, by in walled.all():
        walls.setdefault(w.matter_id, []).append(
            AdminWall(user_id=w.user_id, name=name, reason=w.reason, created_at=w.created_at, created_by=by)
        )
    return [
        AdminMatter(
            id=m.id,
            title=m.title,
            client_name=m.client_name,
            status=m.status,
            created_at=m.created_at,
            closed_at=m.closed_at,
            leads=sorted(leads.get(m.id, [])),
            members=counts.get(m.id, 0),
            walls=walls.get(m.id, []),
        )
        for m in matters
    ]


# --------------------------------------------------------------------------- audit log


def _day_start(d: Any) -> datetime:
    return datetime.combine(d, time.min, tzinfo=INDIA)


def _filtered(f: AuditFilters) -> list[Any]:
    conds: list[Any] = []
    if f.actor_id:
        conds.append(AuditEvent.actor_id == f.actor_id)
    if f.action:
        a = f.action.strip()
        conds.append(
            AuditEvent.action.startswith(a, autoescape=True) if a.endswith(".") else AuditEvent.action == a
        )
    if f.object_type:
        conds.append(AuditEvent.object_type == f.object_type.strip())
    if f.object_id:
        conds.append(AuditEvent.object_id == f.object_id.strip())
    if f.matter_id:
        conds.append(AuditEvent.matter_id == f.matter_id)
    if f.since:
        conds.append(AuditEvent.created_at >= _day_start(f.since))
    if f.until:
        conds.append(AuditEvent.created_at < _day_start(f.until) + timedelta(days=1))
    return conds


async def _rows(db: AsyncSession, conds: list[Any], limit: int) -> list[AuditRow]:
    rows = await db.execute(
        select(AuditEvent, User.name, Matter.title)
        .outerjoin(User, User.id == AuditEvent.actor_id)
        .outerjoin(Matter, Matter.id == AuditEvent.matter_id)
        .where(and_(True, *conds))
        .order_by(AuditEvent.id.desc())
        .limit(limit)
    )
    return [
        AuditRow(
            id=e.id,
            created_at=e.created_at,
            actor_id=e.actor_id,
            actor_name=name,
            action=e.action,
            object_type=e.object_type,
            object_id=e.object_id,
            matter_id=e.matter_id,
            matter_title=title,
            detail=e.detail,
        )
        for e, name, title in rows.all()
    ]


async def audit_page(
    db: AsyncSession, p: Principal, f: AuditFilters, before_id: int | None, limit: int
) -> AuditPage:
    require_admin(p)
    # recorded first, so the admin's own look at the log is in it (once per AUDIT_VIEW_DEDUPE_MINUTES)
    await audit.record(
        db,
        p,
        "audit.view",
        "audit_log",
        detail={k: v for k, v in f.model_dump(mode="json").items() if v is not None},
        dedupe_minutes=AUDIT_VIEW_DEDUPE_MINUTES,
    )
    conds = _filtered(f)
    if before_id is not None:
        conds.append(AuditEvent.id < before_id)
    rows = await _rows(db, conds, limit + 1)
    more = len(rows) > limit
    rows = rows[:limit]
    return AuditPage(events=rows, next_before_id=rows[-1].id if more and rows else None)


async def audit_facets(db: AsyncSession, p: Principal) -> AuditFacets:
    require_admin(p)
    actions = await db.scalars(select(AuditEvent.action).distinct().order_by(AuditEvent.action))
    types = await db.scalars(select(AuditEvent.object_type).distinct().order_by(AuditEvent.object_type))
    return AuditFacets(actions=list(actions.all()), object_types=list(types.all()))


async def audit_check(db: AsyncSession, p: Principal) -> AuditCheck:
    require_admin(p)
    intact, checked, bad = await audit.check_chain(db, p.firm_id)
    await audit.record(db, p, "audit.verify", "audit_log", detail={"intact": intact, "checked": checked})
    return AuditCheck(intact=intact, checked=checked, first_bad_id=bad)


async def audit_csv(db: AsyncSession, p: Principal, f: AuditFilters) -> str:
    """The filtered log as CSV (newest first, at most EXPORT_LIMIT rows), e.g. for a breach report (NFR-10)."""
    require_admin(p)
    rows = await _rows(db, _filtered(f), EXPORT_LIMIT)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["id", "time (UTC)", "person", "action", "object type", "object id", "matter", "detail"])
    for r in rows:
        w.writerow(
            [
                r.id,
                r.created_at.astimezone(UTC).isoformat(timespec="seconds"),
                r.actor_name or "",
                r.action,
                r.object_type,
                r.object_id or "",
                r.matter_title or "",
                _safe_cell(str(r.detail) if r.detail else ""),
            ]
        )
    await audit.record(
        db,
        p,
        "audit.export",
        "audit_log",
        detail={"rows": len(rows), **{k: v for k, v in f.model_dump(mode="json").items() if v is not None}},
    )
    return out.getvalue()


def _safe_cell(v: str) -> str:
    """Spreadsheets run cells that start with = + - @ as formulas: keep them as text."""
    return "'" + v if v[:1] in ("=", "+", "-", "@") else v


# --------------------------------------------------------------------------- the deployment


def _host(url: str | None) -> str:
    return (urlparse(url or "").hostname or "").lower()


def _in_office(url: str | None) -> bool:
    """A model server on this machine or the office network (a private address or a name without dots)."""
    host = _host(url)
    if not host:
        return False
    if host in ("localhost", "host.docker.internal") or "." not in host:
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host.endswith((".local", ".lan", ".internal"))
    return ip.is_private or ip.is_loopback


BENCHMARK_NOTE = (
    "Tested on 16 December 2026 with made-up documents: 14 of 18 benchmark questions right and cited, so the "
    "80% gate was not met (the INSTAVIV safety check blocked 4 because of a planted attack). Nothing was made up. "
    "Passages from matters are sent over HTTPS. Ollama in the office keeps them inside the office network."
)


def _ai_place() -> AIPlace:
    s = get_settings()
    if s.llm_backend == "instaviv":
        return AIPlace(
            backend="instaviv",
            model=s.instaviv_model,
            where=f"INSTAVIV API ({_host(s.instaviv_base_url) or 'not set'}), over the internet",
            leaves_office=True,
            note=BENCHMARK_NOTE,
        )
    if s.llm_backend == "groq":
        return AIPlace(
            backend="groq",
            model=s.llm_default_model,
            where="Groq API, over the internet",
            leaves_office=True,
            note="Passages from matters are sent to Groq over HTTPS.",
        )
    if s.llm_backend == "ollama":
        local = _in_office(s.ollama_url)
        return AIPlace(
            backend="ollama",
            model=s.llm_default_model,
            where=f"Ollama server at {_host(s.ollama_url)}" + (" in the office" if local else ""),
            leaves_office=not local,
            note=None if local else "This Ollama address is not on a private network: check where it runs.",
        )
    return AIPlace(
        backend="fake",
        model=None,
        where="no AI model (fixed test answers)",
        leaves_office=False,
        note="For tests only. Answers are not real.",
    )


def _search_place() -> AIPlace:
    s = get_settings()
    if not s.semantic_enabled:
        return AIPlace(
            backend="none", model=None, where="Keyword search only", leaves_office=False, note=None
        )
    if s.embeddings_backend == "local":
        return AIPlace(
            backend="local", model=s.embeddings_model, where="Inside this app", leaves_office=False, note=None
        )
    if s.embeddings_backend == "fake":
        return AIPlace(backend="fake", model=None, where="Test search model", leaves_office=False, note=None)
    url = s.embeddings_url or (s.ollama_url if s.embeddings_backend == "ollama" else None)
    local = _in_office(url)
    return AIPlace(
        backend=s.embeddings_backend,
        model=s.embeddings_model,
        where=f"{_host(url) or 'not set'}" + (" in the office" if local else ", over the internet"),
        leaves_office=not local,
        note=None,
    )


def deployment(p: Principal) -> Deployment:
    require_admin(p)
    s = get_settings()
    sign_in = "platform" if s.platform_sso else ("development" if s.dev_auth_enabled else "oidc")
    esign = {"none": "off", "fake": "test", "docusign": "docusign"}[s.esign_backend]
    return Deployment(
        env=s.env,
        sign_in=sign_in,
        new_user_role=s.platform_new_user_role if s.platform_sso else None,
        fixed_roles=[FixedRole(email=e, role=r) for e, r in sorted(_fixed_roles().items())],
        ai=_ai_place(),
        search=_search_place(),
        esign=esign,
        simulated_signing=s.dev_mode and s.esign_backend == "fake",
        reminder_emails=mail.enabled() and s.mail_backend != "fake",
        mail_server_set=bool(s.smtp_host),
    )
