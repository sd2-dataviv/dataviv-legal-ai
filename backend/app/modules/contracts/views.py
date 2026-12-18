"""Saved views of the Deadlines and Contracts lists (CTR-11). A view stores filters only: whoever opens a
shared view still sees just the contracts and deadlines they may read."""

import uuid
from datetime import UTC, datetime
from typing import Any, Literal, cast

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Forbidden, NotFound
from app.core.models import User
from app.core.security import Principal
from app.modules.contracts.models import SavedView
from app.modules.contracts.schemas import Person

Page = Literal["deadlines", "contracts"]
FilterValue = str | int | bool | None


class ViewIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    page: Page
    filters: dict[str, FilterValue] = Field(
        default_factory=dict, description="As the list's query parameters"
    )
    shared: bool = Field(default=False, description="Offer it to everyone in the firm")

    @field_validator("filters")
    @classmethod
    def _small(cls, v: dict[str, FilterValue]) -> dict[str, FilterValue]:
        if len(v) > 20 or any(len(k) > 40 or (isinstance(x, str) and len(x) > 200) for k, x in v.items()):
            raise ValueError("at most 20 filters, short names and values")
        return v


class ViewPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    filters: dict[str, FilterValue] | None = None
    shared: bool | None = None


class ViewOut(BaseModel):
    id: uuid.UUID
    name: str
    page: Page
    filters: dict[str, Any]
    shared: bool
    owner: Person
    mine: bool
    updated_at: datetime


async def _out(db: AsyncSession, p: Principal, views: list[SavedView]) -> list[ViewOut]:
    owners = {v.owner_id for v in views}
    names = (
        {r[0]: r[1] for r in (await db.execute(select(User.id, User.name).where(User.id.in_(owners)))).all()}
        if owners
        else {}
    )
    return [
        ViewOut(
            id=v.id,
            name=v.name,
            page=cast(Page, v.page),
            filters=v.filters or {},
            shared=v.shared,
            owner=Person(id=v.owner_id, name=names.get(v.owner_id, "Unknown user")),
            mine=v.owner_id == p.user_id,
            updated_at=v.updated_at,
        )
        for v in views
    ]


async def list_views(db: AsyncSession, p: Principal, page: Page | None) -> list[ViewOut]:
    """Yours, then the ones others shared, by name."""
    stmt = select(SavedView).where(or_(SavedView.owner_id == p.user_id, SavedView.shared.is_(True)))
    if page:
        stmt = stmt.where(SavedView.page == page)
    views = list((await db.scalars(stmt)).all())
    views.sort(key=lambda v: (v.owner_id != p.user_id, v.name.lower()))
    return await _out(db, p, views)


async def create_view(db: AsyncSession, p: Principal, body: ViewIn) -> ViewOut:
    if body.shared and p.role == "client":
        raise Forbidden("Client users cannot share views")
    v = SavedView(
        firm_id=p.firm_id,
        owner_id=p.user_id,
        name=body.name.strip(),
        page=body.page,
        filters=body.filters,
        shared=body.shared,
    )
    db.add(v)
    await db.flush()
    await db.refresh(v)
    [out] = await _out(db, p, [v])
    return out


async def _mine(db: AsyncSession, p: Principal, view_id: uuid.UUID) -> SavedView:
    v = await db.get(SavedView, view_id)
    if v is None or (v.owner_id != p.user_id and not v.shared):
        raise NotFound("View not found")
    if v.owner_id != p.user_id:
        raise Forbidden("Only the person who saved this view can change it. Save your own copy instead")
    return v


async def patch_view(db: AsyncSession, p: Principal, view_id: uuid.UUID, body: ViewPatch) -> ViewOut:
    v = await _mine(db, p, view_id)
    if body.name is not None:
        v.name = body.name.strip()
    if body.filters is not None:
        v.filters = ViewIn(name=v.name, page=cast(Page, v.page), filters=body.filters).filters
    if body.shared is not None:
        v.shared = body.shared
    v.updated_at = datetime.now(UTC)
    await db.flush()
    [out] = await _out(db, p, [v])
    return out


async def delete_view(db: AsyncSession, p: Principal, view_id: uuid.UUID) -> None:
    await db.delete(await _mine(db, p, view_id))
    await db.flush()
