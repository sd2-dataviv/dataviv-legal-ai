"""My notifications (C5): list (unread first), mark read, mark all read; and everything waiting for my approval."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFound
from app.core.permissions import accessible_matter_ids
from app.core.security import Principal
from app.modules.matters.models import Matter
from app.modules.notifications.models import Notification
from app.modules.notifications.schemas import (
    NotificationList,
    NotificationOut,
    Requester,
    UnreadCount,
    WaitingApproval,
)


def _out(n: Notification) -> NotificationOut:
    return NotificationOut(
        id=n.id,
        kind=n.kind,
        title=n.title,
        body=n.body,
        link=n.link,
        read_at=n.read_at,
        created_at=n.created_at,
    )


async def unread_count(db: AsyncSession, p: Principal) -> UnreadCount:
    n = await db.scalar(
        select(func.count()).where(Notification.user_id == p.user_id, Notification.read_at.is_(None))
    )
    return UnreadCount(unread=int(n or 0))


async def list_mine(db: AsyncSession, p: Principal, limit: int) -> NotificationList:
    rows = (
        await db.scalars(
            select(Notification)
            .where(Notification.user_id == p.user_id)
            .order_by(Notification.read_at.is_not(None), Notification.created_at.desc())
            .limit(limit)
        )
    ).all()
    return NotificationList(unread=(await unread_count(db, p)).unread, items=[_out(n) for n in rows])


async def mark_read(db: AsyncSession, p: Principal, notification_id: uuid.UUID) -> NotificationOut:
    n = await db.get(Notification, notification_id)
    if n is None or n.user_id != p.user_id:
        raise NotFound("Notification not found")
    if n.read_at is None:
        n.read_at = datetime.now(UTC)
        await db.flush()
    return _out(n)


async def mark_all_read(db: AsyncSession, p: Principal) -> UnreadCount:
    await db.execute(
        update(Notification)
        .where(Notification.user_id == p.user_id, Notification.read_at.is_(None))
        .values(read_at=datetime.now(UTC))
    )
    return UnreadCount(unread=0)


async def waiting_approvals(db: AsyncSession, p: Principal) -> list[WaitingApproval]:
    """Drafts, workflow steps and agent actions waiting for my decision, oldest first."""
    from app.modules.drafts.approvals import waiting_for  # those modules build on this one, not the reverse
    from app.modules.workflows.service import list_approvals

    allowed = await accessible_matter_ids(db, p)
    if not allowed:
        return []
    titles = dict((await db.execute(select(Matter.id, Matter.title).where(Matter.id.in_(allowed)))).all())
    out: list[WaitingApproval] = []
    for d in await waiting_for(db, p, allowed):
        out.append(
            WaitingApproval(
                subject="draft",
                id=d.draft_id,
                matter_id=d.matter_id,
                matter_title=titles.get(d.matter_id, ""),
                title=d.title,
                message=d.message,
                requested_by=Requester(id=d.requested_by, name=d.requested_by_name),
                requested_at=d.requested_at,
                version_no=d.version_no,
                link=f"/matters/{d.matter_id}/drafts/{d.draft_id}",
            )
        )
    for a in await list_approvals(db, p, mine=True):
        tab = "agents" if a.subject == "agent" else "workflows"
        out.append(
            WaitingApproval(
                subject=a.subject,
                id=a.id,
                matter_id=a.matter_id,
                matter_title=titles.get(a.matter_id, ""),
                title=a.run_name or ("Agent action" if a.subject == "agent" else "Workflow step"),
                message=a.message,
                requested_by=Requester(id=a.requested_by.id, name=a.requested_by.name),
                requested_at=a.created_at,
                link=f"/matters/{a.matter_id}/{tab}/{a.run_id}",
            )
        )
    out.sort(key=lambda w: w.requested_at)
    return out
