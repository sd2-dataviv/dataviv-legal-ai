"""The single source of truth for matter access (FND-03, FND-04; ADR-004).

API routes, retrieval filters and agent tools ALL call these functions. Never write an ad-hoc
membership query elsewhere: when OpenFGA replaces the internals, only this file changes.
"""

import uuid
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit
from app.core.errors import Conflict, Forbidden, NotFound
from app.core.models import User
from app.core.security import Principal
from app.modules.matters.models import EthicalWall, Matter, MatterMember

# Matter roles that may manage membership and approve gated actions
MANAGER_ROLES = frozenset({"lead", "partner"})
# Matter roles that may change matter work product (drafts, review tables); viewers only read and comment
EDIT_ROLES = frozenset({"lead", "partner", "member"})
# The role a firm admin has on the contract register of a matter they are not a member of: read only
REGISTER_ADMIN = "firm_admin"
# Firm roles that never act on a matter as a member: clients would see internal drafts and notes (gap C20).
# Clients get to shared documents another way (guest links), never through matter membership.
NO_MATTER_ROLES = frozenset({"client"})
# Firm roles that never approve (SRS section 2: juniors and paralegals do not approve; gap C21). They cannot be
# made lead or partner on a matter, and if old data says they are, they act as an ordinary member.
NON_APPROVER_ROLES = frozenset({"junior", "paralegal"})
CLOSED_MATTER = "This matter is closed. Ask the matter lead to reopen it before adding or changing work."


def effective_matter_role(firm_role: str, matter_role: str | None) -> str | None:
    """The matter role a person really acts with, given their firm role (the one rule for C20 and C21)."""
    if matter_role is None or firm_role in NO_MATTER_ROLES:
        return None
    if firm_role in NON_APPROVER_ROLES and matter_role in MANAGER_ROLES:
        return "member"
    return matter_role


def matter_role_refusal(firm_role: str, matter_role: str) -> str | None:
    """Why someone with this firm role cannot hold this matter role, or None if they can."""
    if firm_role in NO_MATTER_ROLES:
        return "A client cannot be a member of a matter: members see internal drafts and notes."
    if firm_role in NON_APPROVER_ROLES and matter_role in MANAGER_ROLES:
        who = "A paralegal" if firm_role == "paralegal" else "A junior"
        return f"{who} cannot be lead or partner on a matter, because those roles approve work."
    return None


async def accessible_matter_ids(db: AsyncSession, principal: Principal) -> set[uuid.UUID]:
    """Matters the principal is a member of, minus any they are walled from.

    Admins get NO implicit content access (SRS §2): they must be members like anyone else.
    Clients get none at all (NO_MATTER_ROLES), and switched-off accounts none either.
    """
    if principal.role in NO_MATTER_ROLES:
        return set()
    member_of = (
        select(MatterMember.matter_id)
        .join(User, User.id == MatterMember.user_id)
        .where(MatterMember.user_id == principal.user_id, User.is_active.is_(True))
    )
    walled = select(EthicalWall.matter_id).where(EthicalWall.user_id == principal.user_id)
    rows = await db.scalars(member_of.except_(walled))
    return set(rows.all())


async def matter_roles(db: AsyncSession, principal: Principal) -> dict[uuid.UUID, str]:
    """The accessible matters with the principal's role on each, for lists that span matters."""
    allowed = await accessible_matter_ids(db, principal)
    rows = await db.execute(
        select(MatterMember.matter_id, MatterMember.matter_role).where(
            MatterMember.user_id == principal.user_id
        )
    )
    out: dict[uuid.UUID, str] = {}
    for mid, role in rows.all():
        effective = effective_matter_role(principal.role, role) if mid in allowed else None
        if effective is not None:
            out[mid] = effective
    return out


async def matter_role(db: AsyncSession, principal: Principal, matter_id: uuid.UUID) -> str | None:
    """The principal's role on a matter, or None if not a member or walled."""
    return await user_matter_role(db, principal.user_id, matter_id)


async def user_matter_role(db: AsyncSession, user_id: uuid.UUID, matter_id: uuid.UUID) -> str | None:
    """Any user's role on a matter (e.g. a chosen approver), or None if not a member, walled or switched off.

    The role is the one the person acts with (effective_matter_role): a client never has one, and a junior or
    paralegal recorded as lead or partner acts as a member, so they never approve.
    """
    walled = await db.scalar(
        select(EthicalWall.id).where(EthicalWall.user_id == user_id, EthicalWall.matter_id == matter_id)
    )
    if walled:
        return None
    row = (
        await db.execute(
            select(MatterMember.matter_role, User.role)
            .join(User, User.id == MatterMember.user_id)
            .where(
                MatterMember.user_id == user_id,
                MatterMember.matter_id == matter_id,
                User.is_active.is_(True),
            )
        )
    ).first()
    return None if row is None else effective_matter_role(row[1], row[0])


async def require_matter_access(db: AsyncSession, principal: Principal, matter_id: uuid.UUID) -> str:
    """Return the principal's matter role, or raise NotFound (ADR-007) and audit the denial."""
    role = await matter_role(db, principal, matter_id)
    if role is None:
        await audit.record_isolated(principal, "matter.access_denied", "matter", matter_id, matter_id)
        raise NotFound("Matter not found")
    return role


async def require_matter_manager(db: AsyncSession, principal: Principal, matter_id: uuid.UUID) -> None:
    role = await require_matter_access(db, principal, matter_id)
    if role not in MANAGER_ROLES:
        raise Forbidden("Only the matter lead or a partner on the matter can do this")


# --------------------------------------------------------------------------- closed matters (gap C22)
# A closed matter is read only: people still open it, read and download, but nothing new is added or changed
# until the lead reopens it. Every module that adds or changes matter work calls require_matter_open (or
# require_matter_editor) before it does; database triggers (migration 0019) refuse new documents, drafts, draft
# versions, review tables, workflow and agent runs, contracts and deadlines on a closed matter as a backstop.


async def matter_is_closed(db: AsyncSession, matter_id: uuid.UUID) -> bool:
    return await db.scalar(select(Matter.status).where(Matter.id == matter_id)) == "closed"


async def closed_matter_ids(db: AsyncSession, matter_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    """Which of these matters are closed: their work is shown read only (can_edit false)."""
    ids = set(matter_ids)
    if not ids:
        return set()
    return set(
        (await db.scalars(select(Matter.id).where(Matter.id.in_(ids), Matter.status == "closed"))).all()
    )


async def require_matter_open(db: AsyncSession, matter_id: uuid.UUID) -> None:
    """Raise Conflict (409) with a plain explanation when the matter is closed."""
    if await matter_is_closed(db, matter_id):
        raise Conflict(CLOSED_MATTER)


async def require_matter_editor(db: AsyncSession, principal: Principal, matter_id: uuid.UUID) -> str:
    """Access (else 404), a role that may change work (else 403) and an open matter (else 409). Returns the role."""
    role = await require_matter_access(db, principal, matter_id)
    if role not in EDIT_ROLES:
        raise Forbidden("Viewers can read this matter but not change it")
    await require_matter_open(db, matter_id)
    return role


# --------------------------------------------------------------------------- contract register
# The one exception to "admins get no implicit content access": the firm's contract register (Step 10).
# Firm admins read every matter's contracts and deadlines, read only, unless walled from the matter. They
# still cannot open the matter, its documents, drafts or anything else without being added to it.


async def register_roles(db: AsyncSession, principal: Principal) -> dict[uuid.UUID, str]:
    """Matters whose contracts and deadlines the principal reads, with their role (REGISTER_ADMIN when not a member)."""
    roles = await matter_roles(db, principal)
    if principal.is_admin:
        walled = select(EthicalWall.matter_id).where(EthicalWall.user_id == principal.user_id)
        everything = select(Matter.id).where(Matter.firm_id == principal.firm_id)
        for mid in (await db.scalars(everything.except_(walled))).all():
            roles.setdefault(mid, REGISTER_ADMIN)
    return roles


async def register_role(db: AsyncSession, principal: Principal, matter_id: uuid.UUID) -> str | None:
    """The principal's role on a matter's contract register (REGISTER_ADMIN for an admin off it), or None."""
    role = await matter_role(db, principal, matter_id)
    if role is not None or not principal.is_admin:
        return role
    walled = await db.scalar(
        select(EthicalWall.id).where(
            EthicalWall.user_id == principal.user_id, EthicalWall.matter_id == matter_id
        )
    )
    if walled or not await db.scalar(select(Matter.id).where(Matter.id == matter_id)):
        return None
    return REGISTER_ADMIN


async def require_register_access(db: AsyncSession, principal: Principal, matter_id: uuid.UUID) -> str:
    """register_role, or NotFound (audited like any denial)."""
    role = await register_role(db, principal, matter_id)
    if role is None:
        await audit.record_isolated(principal, "matter.access_denied", "matter", matter_id, matter_id)
        raise NotFound("Matter not found")
    return role
