"""Firm administration endpoints (gap C15). Every endpoint is for firm admins only; every change is audited."""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import DB, CurrentPrincipal
from app.modules.admin import service
from app.modules.admin.schemas import (
    AdminMatter,
    AdminUser,
    AdminUserUpdate,
    AuditCheck,
    AuditFacets,
    AuditFilters,
    AuditPage,
    Deployment,
)

router = APIRouter(prefix="/v1/admin", tags=["admin"])


def _filters(
    actor_id: uuid.UUID | None = None,
    action: Annotated[str | None, Query(max_length=100)] = None,
    object_type: Annotated[str | None, Query(max_length=100)] = None,
    object_id: Annotated[str | None, Query(max_length=200)] = None,
    matter_id: uuid.UUID | None = None,
    since: date | None = None,
    until: date | None = None,
) -> AuditFilters:
    return AuditFilters(
        actor_id=actor_id,
        action=action or None,
        object_type=object_type or None,
        object_id=object_id or None,
        matter_id=matter_id,
        since=since,
        until=until,
    )


Filters = Annotated[AuditFilters, Depends(_filters)]


@router.get("/users", response_model=list[AdminUser])
async def list_users(p: CurrentPrincipal, db: DB) -> list[AdminUser]:
    """Everyone in the firm, switched-off accounts included, with their role and how many matters they are on."""
    return await service.list_users(db, p)


@router.patch("/users/{user_id}", response_model=AdminUser)
async def update_user(user_id: uuid.UUID, body: AdminUserUpdate, p: CurrentPrincipal, db: DB) -> AdminUser:
    """Change someone's firm role, or switch their account off or on again."""
    return await service.update_user(db, p, user_id, body)


@router.get("/matters", response_model=list[AdminMatter])
async def list_matters(p: CurrentPrincipal, db: DB) -> list[AdminMatter]:
    """Every matter with its leads, number of members and ethical walls. No documents or other content."""
    return await service.list_matters(db, p)


@router.get("/deployment", response_model=Deployment)
async def deployment(p: CurrentPrincipal) -> Deployment:
    """How this server is set up: sign-in, where the AI runs and whether document text leaves the office."""
    return service.deployment(p)


@router.get("/audit", response_model=AuditPage)
async def audit_log(
    p: CurrentPrincipal,
    db: DB,
    f: Filters,
    before_id: int | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> AuditPage:
    """The firm's audit trail, newest first. `action` ending in "." matches every action that starts with it."""
    return await service.audit_page(db, p, f, before_id, limit)


@router.get("/audit/facets", response_model=AuditFacets)
async def audit_facets(p: CurrentPrincipal, db: DB) -> AuditFacets:
    """The actions and object types that occur in the trail, for the filters."""
    return await service.audit_facets(db, p)


@router.get("/audit/verify", response_model=AuditCheck)
async def audit_verify(p: CurrentPrincipal, db: DB) -> AuditCheck:
    """Recompute the hash chain: tells whether any event was changed, removed, reordered or moved in time."""
    return await service.audit_check(db, p)


@router.get("/audit/export")
async def audit_export(p: CurrentPrincipal, db: DB, f: Filters) -> Response:
    """The filtered trail as a CSV file (at most 10,000 events)."""
    body = await service.audit_csv(db, p, f)
    return Response(
        content="\ufeff" + body,  # BOM: Excel then reads the file as UTF-8
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename*=UTF-8''audit-log.csv"},
    )
