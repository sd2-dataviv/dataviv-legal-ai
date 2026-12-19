import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import DB, CurrentPrincipal
from app.modules.notifications import service
from app.modules.notifications.schemas import NotificationList, NotificationOut, UnreadCount, WaitingApproval

router = APIRouter(prefix="/v1/notifications", tags=["notifications"])


@router.get("", response_model=NotificationList)
async def list_mine(
    p: CurrentPrincipal, db: DB, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> NotificationList:
    """My notifications: unread first, then newest first."""
    return await service.list_mine(db, p, limit)


@router.get("/unread-count", response_model=UnreadCount)
async def unread_count(p: CurrentPrincipal, db: DB) -> UnreadCount:
    """Cheap enough to poll every half minute (the bell in the console)."""
    return await service.unread_count(db, p)


@router.get("/approvals", response_model=list[WaitingApproval])
async def waiting_approvals(p: CurrentPrincipal, db: DB) -> list[WaitingApproval]:
    """Drafts, workflow steps and agent actions waiting for my decision, in every matter I can open."""
    return await service.waiting_approvals(db, p)


@router.post("/read-all", response_model=UnreadCount)
async def mark_all_read(p: CurrentPrincipal, db: DB) -> UnreadCount:
    return await service.mark_all_read(db, p)


@router.post("/{notification_id}/read", response_model=NotificationOut)
async def mark_read(notification_id: uuid.UUID, p: CurrentPrincipal, db: DB) -> NotificationOut:
    return await service.mark_read(db, p, notification_id)
