import uuid

from fastapi import APIRouter, Response, status

from app.api.deps import DB, CurrentPrincipal
from app.modules.matters import service
from app.modules.matters.schemas import (
    MatterClose,
    MatterCreate,
    MatterOut,
    MatterPeople,
    MatterUpdate,
    MemberAdd,
    MemberOut,
    MemberUpdate,
    WallCreate,
    WallLift,
)

router = APIRouter(prefix="/v1/matters", tags=["matters"])


def _out(matter: object, role: str | None) -> MatterOut:
    out = MatterOut.model_validate(matter)
    out.my_role = role  # type: ignore[assignment]
    return out


@router.post("", response_model=MatterOut, status_code=status.HTTP_201_CREATED)
async def create_matter(body: MatterCreate, p: CurrentPrincipal, db: DB) -> MatterOut:
    matter, role = await service.create_matter(db, p, body)
    return _out(matter, role)


@router.get("", response_model=list[MatterOut])
async def list_matters(p: CurrentPrincipal, db: DB) -> list[MatterOut]:
    return [_out(m, r) for m, r in await service.list_matters(db, p)]


@router.get("/{matter_id}", response_model=MatterOut)
async def get_matter(matter_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> MatterOut:
    matter, role = await service.get_matter(db, p, matter_id)
    return _out(matter, role)


@router.patch("/{matter_id}", response_model=MatterOut)
async def update_matter(matter_id: uuid.UUID, body: MatterUpdate, p: CurrentPrincipal, db: DB) -> MatterOut:
    """Change the matter's details: its lead or a partner on it, or a firm admin. Not while it is closed."""
    matter, role = await service.update_matter(db, p, matter_id, body)
    return _out(matter, role)


@router.post("/{matter_id}/close", response_model=MatterOut)
async def close_matter(matter_id: uuid.UUID, body: MatterClose, p: CurrentPrincipal, db: DB) -> MatterOut:
    """Close the matter: it stays readable, but nothing new can be added or changed until it is reopened."""
    matter, role = await service.close_matter(db, p, matter_id, body)
    return _out(matter, role)


@router.post("/{matter_id}/reopen", response_model=MatterOut)
async def reopen_matter(matter_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> MatterOut:
    matter, role = await service.reopen_matter(db, p, matter_id)
    return _out(matter, role)


@router.get("/{matter_id}/people", response_model=MatterPeople)
async def matter_people(matter_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> MatterPeople:
    """Members (with names and roles) and ethical walls on this matter."""
    return await service.matter_people(db, p, matter_id)


@router.post("/{matter_id}/members", response_model=MemberOut, status_code=status.HTTP_201_CREATED)
async def add_member(matter_id: uuid.UUID, body: MemberAdd, p: CurrentPrincipal, db: DB) -> MemberOut:
    return MemberOut.model_validate(await service.add_member(db, p, matter_id, body))


@router.patch("/{matter_id}/members/{user_id}", response_model=MemberOut)
async def change_member(
    matter_id: uuid.UUID, user_id: uuid.UUID, body: MemberUpdate, p: CurrentPrincipal, db: DB
) -> MemberOut:
    """Change a member's matter role (the lead or a partner on the matter). A matter always keeps a lead."""
    return MemberOut.model_validate(await service.change_member(db, p, matter_id, user_id, body))


@router.delete("/{matter_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(matter_id: uuid.UUID, user_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> Response:
    await service.remove_member(db, p, matter_id, user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{matter_id}/walls", status_code=status.HTTP_201_CREATED)
async def create_wall(matter_id: uuid.UUID, body: WallCreate, p: CurrentPrincipal, db: DB) -> dict[str, str]:
    wall = await service.create_wall(db, p, matter_id, body)
    return {"id": str(wall.id)}


@router.post("/{matter_id}/walls/{user_id}/lift", status_code=status.HTTP_204_NO_CONTENT)
async def lift_wall(
    matter_id: uuid.UUID, user_id: uuid.UUID, body: WallLift, p: CurrentPrincipal, db: DB
) -> Response:
    """Firm admins only. The person may then be added to the matter again; they are not added back by this."""
    await service.lift_wall(db, p, matter_id, user_id, body)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
