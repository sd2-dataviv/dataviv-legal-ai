"""The firm's clause library (CLS-01). Everyone but client users reads it; partners and admins change it,
like playbooks: the library is the firm's standard, not one person's notes."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit
from app.core.errors import Conflict, Forbidden, NotFound
from app.core.models import User
from app.core.security import Principal
from app.modules.clauses.models import Clause
from app.modules.clauses.schemas import ClauseIn, ClauseOut, ClausePatch, Person
from app.modules.clauses.starter import STARTER

AUTHORS = frozenset({"partner", "admin"})


def _read(p: Principal) -> None:
    if p.role == "client":
        raise Forbidden("Client users do not see the clause library")


def _write(p: Principal) -> None:
    if p.role not in AUTHORS:
        raise Forbidden("Only partners and admins can change the clause library")


async def _out(db: AsyncSession, p: Principal, rows: list[Clause]) -> list[ClauseOut]:
    ids = {c.updated_by for c in rows}
    names = (
        {r[0]: r[1] for r in (await db.execute(select(User.id, User.name).where(User.id.in_(ids)))).all()}
        if ids
        else {}
    )
    return [
        ClauseOut(
            id=c.id,
            title=c.title,
            category=c.category,
            body=c.body,
            guidance=c.guidance,
            updated_by=Person(id=c.updated_by, name=names.get(c.updated_by, "Unknown user")),
            updated_at=c.updated_at,
            can_edit=p.role in AUTHORS,
        )
        for c in rows
    ]


async def list_clauses(
    db: AsyncSession, p: Principal, q: str | None, category: str | None
) -> list[ClauseOut]:
    _read(p)
    stmt = select(Clause).where(Clause.deleted_at.is_(None))
    if category:
        stmt = stmt.where(Clause.category == category)
    if q and q.strip():
        term = q.strip()
        stmt = stmt.where(
            or_(
                *(
                    col.icontains(term, autoescape=True)
                    for col in (Clause.title, Clause.body, Clause.guidance)
                )
            )
        )
    rows = list((await db.scalars(stmt.order_by(Clause.category, Clause.title))).all())
    return await _out(db, p, rows)


async def _clause(db: AsyncSession, clause_id: uuid.UUID) -> Clause:
    c = await db.get(Clause, clause_id)
    if c is None or c.deleted_at is not None:
        raise NotFound("Clause not found")
    return c


async def create_clause(db: AsyncSession, p: Principal, body: ClauseIn) -> ClauseOut:
    _write(p)
    c = Clause(
        firm_id=p.firm_id,
        title=body.title.strip(),
        category=body.category.strip(),
        body=body.body.strip(),
        guidance=(body.guidance or "").strip() or None,
        created_by=p.user_id,
        updated_by=p.user_id,
    )
    db.add(c)
    await db.flush()
    await db.refresh(c)
    await audit.record(db, p, "clause.create", "clause", c.id, None, {"title": c.title})
    [out] = await _out(db, p, [c])
    return out


async def patch_clause(db: AsyncSession, p: Principal, clause_id: uuid.UUID, body: ClausePatch) -> ClauseOut:
    _write(p)
    c = await _clause(db, clause_id)
    fields = body.model_dump(exclude_unset=True)
    for name, value in fields.items():
        if name == "guidance":
            value = (value or "").strip() or None
        elif value is not None:
            value = value.strip()
        else:
            continue
        setattr(c, name, value)
    c.updated_by, c.updated_at = p.user_id, datetime.now(UTC)
    await db.flush()
    await audit.record(db, p, "clause.update", "clause", c.id, None, {"fields": sorted(fields)})
    [out] = await _out(db, p, [c])
    return out


async def delete_clause(db: AsyncSession, p: Principal, clause_id: uuid.UUID) -> None:
    _write(p)
    c = await _clause(db, clause_id)
    c.deleted_at = datetime.now(UTC)
    await audit.record(db, p, "clause.delete", "clause", c.id, None, {"title": c.title})


async def add_starter(db: AsyncSession, p: Principal) -> list[ClauseOut]:
    """Add the starter clauses to an empty library."""
    _write(p)
    if await db.scalar(select(Clause.id).where(Clause.deleted_at.is_(None)).limit(1)):
        raise Conflict("The library already has clauses. Add more one by one")
    for s in STARTER:
        db.add(
            Clause(
                firm_id=p.firm_id,
                title=s["title"],
                category=s["category"],
                body=s["body"],
                guidance=s["guidance"] or None,
                created_by=p.user_id,
                updated_by=p.user_id,
            )
        )
    await db.flush()
    await audit.record(db, p, "clause.starter", "clause", None, None, {"added": len(STARTER)})
    return await list_clauses(db, p, None, None)
