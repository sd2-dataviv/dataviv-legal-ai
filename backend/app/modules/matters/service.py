"""Matter business logic. No HTTP here; routers call these functions."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit
from app.core.errors import Conflict, Forbidden, NotFound, Unprocessable
from app.core.models import User
from app.core.permissions import (
    accessible_matter_ids,
    effective_matter_role,
    matter_role,
    matter_role_refusal,
    require_matter_access,
    require_matter_manager,
)
from app.core.security import Principal
from app.modules.matters.models import EthicalWall, Matter, MatterMember
from app.modules.matters.schemas import (
    MatterClose,
    MatterCreate,
    MatterPeople,
    MatterUpdate,
    MemberAdd,
    MemberDetail,
    MemberUpdate,
    WallCreate,
    WallLift,
    WallOut,
)

CAN_OPEN_MATTERS = frozenset({"partner", "associate", "admin"})


async def create_matter(db: AsyncSession, p: Principal, data: MatterCreate) -> tuple[Matter, str]:
    if p.role not in CAN_OPEN_MATTERS:
        raise Forbidden("Your role cannot open matters")
    matter = Matter(firm_id=p.firm_id, created_by=p.user_id, **data.model_dump())
    db.add(matter)
    await db.flush()
    db.add(MatterMember(firm_id=p.firm_id, matter_id=matter.id, user_id=p.user_id, matter_role="lead"))
    await audit.record(db, p, "matter.create", "matter", matter.id, matter.id, {"title": matter.title})
    return matter, "lead"


async def list_matters(db: AsyncSession, p: Principal) -> list[tuple[Matter, str]]:
    ids = await accessible_matter_ids(db, p)
    if not ids:
        return []
    rows = await db.execute(
        select(Matter, MatterMember.matter_role)
        .join(MatterMember, (MatterMember.matter_id == Matter.id) & (MatterMember.user_id == p.user_id))
        .where(Matter.id.in_(ids))
        .order_by(Matter.created_at.desc())
    )
    out: list[tuple[Matter, str]] = []
    for m, r in rows.all():
        role = effective_matter_role(p.role, r)
        if role is not None:
            out.append((m, role))
    return out


async def get_matter(db: AsyncSession, p: Principal, matter_id: uuid.UUID) -> tuple[Matter, str]:
    role = await require_matter_access(db, p, matter_id)
    matter = await db.get(Matter, matter_id)
    if matter is None:  # pragma: no cover - membership implies existence
        raise NotFound("Matter not found")
    return matter, role


# --------------------------------------------------------------------------- editing and closing (gap C22)


async def _managed_matter(db: AsyncSession, p: Principal, matter_id: uuid.UUID) -> tuple[Matter, str | None]:
    """The matter, for its lead or a partner on it, or for a firm admin (who need not be a member).

    A firm admin may change a matter's details and close or reopen it (firm housekeeping), but this gives them no
    access to its content. An ethical wall keeps an admin out here too.
    """
    role = await matter_role(db, p, matter_id)
    if role is None and p.is_admin:
        walled = await db.scalar(
            select(EthicalWall.id).where(EthicalWall.user_id == p.user_id, EthicalWall.matter_id == matter_id)
        )
        matter = None if walled else await db.get(Matter, matter_id, with_for_update=True)
        if matter is None:
            raise NotFound("Matter not found")
        return matter, None
    await require_matter_manager(db, p, matter_id)
    matter = await db.get(Matter, matter_id, with_for_update=True)
    if matter is None:  # pragma: no cover - membership implies existence
        raise NotFound("Matter not found")
    return matter, role


async def update_matter(
    db: AsyncSession, p: Principal, matter_id: uuid.UUID, data: MatterUpdate
) -> tuple[Matter, str | None]:
    matter, role = await _managed_matter(db, p, matter_id)
    if matter.status == "closed":
        raise Conflict("This matter is closed. Reopen it to change its details.")
    sent = data.model_dump(exclude_unset=True)
    for required in ("title", "client_name", "matter_type"):
        if required in sent and sent[required] is None:
            raise Unprocessable(f"{required.replace('_', ' ').capitalize()} cannot be empty")
    changes: dict[str, dict[str, str | None]] = {}
    for field, value in sent.items():
        if isinstance(value, str):
            value = value.strip() or None
        if getattr(matter, field) != value:
            changes[field] = {"from": getattr(matter, field), "to": value}
            setattr(matter, field, value)
    if changes:
        matter.updated_at = datetime.now(UTC)
        await db.flush()
        await audit.record(db, p, "matter.update", "matter", matter.id, matter.id, {"changes": changes})
    return matter, role


async def close_matter(
    db: AsyncSession, p: Principal, matter_id: uuid.UUID, data: MatterClose
) -> tuple[Matter, str | None]:
    matter, role = await _managed_matter(db, p, matter_id)
    if matter.status == "closed":
        raise Conflict("This matter is already closed")
    now = datetime.now(UTC)
    before = matter.status
    matter.status, matter.closed_at, matter.closed_by, matter.updated_at = "closed", now, p.user_id, now
    await db.flush()
    note = (data.note or "").strip() or None
    await audit.record(
        db, p, "matter.close", "matter", matter.id, matter.id, {"from_status": before, "note": note}
    )
    return matter, role


async def reopen_matter(db: AsyncSession, p: Principal, matter_id: uuid.UUID) -> tuple[Matter, str | None]:
    matter, role = await _managed_matter(db, p, matter_id)
    if matter.status != "closed":
        raise Conflict("This matter is not closed")
    matter.status, matter.closed_at, matter.closed_by = "open", None, None
    matter.updated_at = datetime.now(UTC)
    await db.flush()
    await audit.record(db, p, "matter.reopen", "matter", matter.id, matter.id, {})
    return matter, role


# --------------------------------------------------------------------------- members (gaps C15, C20, C21)


async def _firm_user(db: AsyncSession, user_id: uuid.UUID) -> User:
    user = await db.get(User, user_id)  # RLS: users of other firms are invisible
    if user is None:
        raise NotFound("User not found")
    return user


async def _lead_count(db: AsyncSession, matter_id: uuid.UUID) -> int:
    n = await db.scalar(
        select(func.count())
        .select_from(MatterMember)
        .where(MatterMember.matter_id == matter_id, MatterMember.matter_role == "lead")
    )
    return int(n or 0)


async def add_member(db: AsyncSession, p: Principal, matter_id: uuid.UUID, data: MemberAdd) -> MatterMember:
    await require_matter_manager(db, p, matter_id)
    user = await _firm_user(db, data.user_id)
    refusal = matter_role_refusal(user.role, data.matter_role)
    if refusal:
        raise Unprocessable(refusal)
    if not user.is_active:
        raise Unprocessable(f"{user.name}'s account is switched off. A firm admin can switch it back on.")
    if await db.get(MatterMember, (matter_id, data.user_id)):
        raise Conflict("User is already a member")
    walled = await db.scalar(
        select(EthicalWall.id).where(EthicalWall.matter_id == matter_id, EthicalWall.user_id == data.user_id)
    )
    if walled:
        raise Conflict("User is behind an ethical wall for this matter")
    member = MatterMember(
        firm_id=p.firm_id, matter_id=matter_id, user_id=data.user_id, matter_role=data.matter_role
    )
    db.add(member)
    await audit.record(db, p, "matter.member_add", "matter", matter_id, matter_id, data.model_dump())
    return member


async def _member(db: AsyncSession, matter_id: uuid.UUID, user_id: uuid.UUID) -> MatterMember:
    member = await db.get(MatterMember, (matter_id, user_id), with_for_update=True)
    if member is None:
        raise NotFound("That person is not a member of this matter")
    return member


async def change_member(
    db: AsyncSession, p: Principal, matter_id: uuid.UUID, user_id: uuid.UUID, data: MemberUpdate
) -> MatterMember:
    """Change a member's matter role. A matter always keeps at least one lead."""
    await require_matter_manager(db, p, matter_id)
    await db.get(Matter, matter_id, with_for_update=True)  # one membership change per matter at a time
    member = await _member(db, matter_id, user_id)
    if member.matter_role == data.matter_role:
        return member
    user = await _firm_user(db, user_id)
    refusal = matter_role_refusal(user.role, data.matter_role)
    if refusal:
        raise Unprocessable(refusal)
    if member.matter_role == "lead" and await _lead_count(db, matter_id) <= 1:
        raise Conflict("A matter needs a lead. Make someone else lead first.")
    before = member.matter_role
    member.matter_role = data.matter_role
    await db.flush()
    await audit.record(
        db,
        p,
        "matter.member_change",
        "matter",
        matter_id,
        matter_id,
        {"user_id": str(user_id), "from": before, "to": data.matter_role},
    )
    return member


async def remove_member(db: AsyncSession, p: Principal, matter_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """Take someone off a matter. A matter always keeps at least one lead."""
    await require_matter_manager(db, p, matter_id)
    await db.get(Matter, matter_id, with_for_update=True)
    member = await _member(db, matter_id, user_id)
    if member.matter_role == "lead" and await _lead_count(db, matter_id) <= 1:
        raise Conflict("A matter needs a lead. Make someone else lead before removing this person.")
    role = member.matter_role
    await db.execute(
        delete(MatterMember).where(MatterMember.matter_id == matter_id, MatterMember.user_id == user_id)
    )
    await audit.record(
        db, p, "matter.member_remove", "matter", matter_id, matter_id, {"user_id": str(user_id), "role": role}
    )


# --------------------------------------------------------------------------- ethical walls


async def create_wall(db: AsyncSession, p: Principal, matter_id: uuid.UUID, data: WallCreate) -> EthicalWall:
    """Admins (conflicts team) raise walls; a wall also removes any existing membership (even the only lead's:
    the wall wins, and the matter then needs a new lead)."""
    if not p.is_admin:
        raise Forbidden("Only firm admins can raise ethical walls")
    if await db.get(Matter, matter_id) is None:
        raise NotFound("Matter not found")
    if await db.get(User, data.user_id) is None:
        raise NotFound("User not found")
    if await db.scalar(
        select(EthicalWall.id).where(EthicalWall.matter_id == matter_id, EthicalWall.user_id == data.user_id)
    ):
        raise Conflict("That person is already screened off this matter")
    wall = EthicalWall(
        firm_id=p.firm_id, matter_id=matter_id, user_id=data.user_id, reason=data.reason, created_by=p.user_id
    )
    db.add(wall)
    await db.execute(
        delete(MatterMember).where(MatterMember.matter_id == matter_id, MatterMember.user_id == data.user_id)
    )
    await audit.record(db, p, "matter.wall_create", "matter", matter_id, matter_id, data.model_dump())
    return wall


async def lift_wall(
    db: AsyncSession, p: Principal, matter_id: uuid.UUID, user_id: uuid.UUID, data: WallLift
) -> None:
    """Admins lift a wall. The person does not get their membership back: a lead adds them again if needed."""
    if not p.is_admin:
        raise Forbidden("Only firm admins can lift ethical walls")
    wall = await db.scalar(
        select(EthicalWall).where(EthicalWall.matter_id == matter_id, EthicalWall.user_id == user_id)
    )
    if wall is None:
        raise NotFound("There is no wall for that person on this matter")
    raised = {"reason": wall.reason, "raised_by": str(wall.created_by), "raised_at": wall.created_at}
    await db.execute(delete(EthicalWall).where(EthicalWall.id == wall.id))
    await audit.record(
        db,
        p,
        "matter.wall_lift",
        "matter",
        matter_id,
        matter_id,
        {"user_id": str(user_id), "reason": data.reason.strip(), "wall": raised},
    )


async def matter_people(db: AsyncSession, p: Principal, matter_id: uuid.UUID) -> MatterPeople:
    """Members and ethical walls of a matter. Any member may see who else is on it."""
    await require_matter_access(db, p, matter_id)
    members = await db.execute(
        select(User.id, User.name, User.email, User.role, MatterMember.matter_role)
        .join(MatterMember, MatterMember.user_id == User.id)
        .where(MatterMember.matter_id == matter_id)
        .order_by(User.name)
    )
    walls = await db.execute(
        select(User.id, User.name, EthicalWall.reason, EthicalWall.created_at)
        .join(EthicalWall, EthicalWall.user_id == User.id)
        .where(EthicalWall.matter_id == matter_id)
        .order_by(EthicalWall.created_at)
    )
    return MatterPeople(
        members=[
            MemberDetail(user_id=r[0], name=r[1], email=r[2], firm_role=r[3], matter_role=r[4])
            for r in members
        ],
        walls=[WallOut(user_id=r[0], name=r[1], reason=r[2], created_at=r[3]) for r in walls],
    )
