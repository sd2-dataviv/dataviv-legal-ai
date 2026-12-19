"""E-mail copies of notifications (C5). Sent in the background, never inside a request.

``notify`` marks rows ``pending``; once the request's transaction commits, ``send_soon`` starts a background task
for that firm. The worker's ``sweep`` (every minute) picks up whatever is left: a send that failed (tried up to
three times), or one claimed by a process that stopped. Claims use ``FOR UPDATE SKIP LOCKED``, so two processes
never send the same e-mail. No message body is logged.
"""

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
from html import escape

from sqlalchemy import or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import mail
from app.core.config import get_settings
from app.core.models import User
from app.db.session import get_engine, tenant_session
from app.modules.notifications.models import Notification

log = logging.getLogger("dataviv.notifications")

MAX_ATTEMPTS = 3
BATCH = 50
RECLAIM_AFTER = timedelta(minutes=10)  # claimed this long ago and still "sending": its process stopped

_tasks: set[asyncio.Task[int]] = set()


def console_link(path: str | None) -> str | None:
    """The full address of a console path, when DATAVIV_APP_URL is set (given with or without /ui)."""
    base = (get_settings().app_url or "").rstrip("/")
    if not base or not path:
        return None
    base = base + "/" if base.endswith("/ui") else base + "/ui/"
    return f"{base}#{path}"


def compose(to: User, n: Notification) -> mail.Mail:
    link = console_link(n.link)
    lines = [f"Dear {to.name},", "", n.title]
    if n.body:
        lines += ["", n.body]
    lines += ["", f"Open it in Dataviv AI OS: {link}" if link else "Open Dataviv AI OS to see it."]
    lines += [
        "",
        "You get this e-mail because of your work on this matter. All your alerts are under the bell.",
    ]
    html = (
        "<div style='font-family:Segoe UI,Arial,sans-serif;font-size:14px;color:#1b2433'>"
        f"<p>Dear {escape(to.name)},</p><p><b>{escape(n.title)}</b></p>"
        + (f"<p style='white-space:pre-wrap'>{escape(n.body)}</p>" if n.body else "")
        + (
            f"<p><a href='{escape(link)}'>Open it in Dataviv AI OS</a></p>"
            if link
            else "<p>Open Dataviv AI OS to see it.</p>"
        )
        + "<p style='color:#5e6878;font-size:12px'>You get this e-mail because of your work on this matter. "
        "All your alerts are under the bell.</p></div>"
    )
    return mail.Mail(to=to.email, subject=n.title, text="\n".join(lines), html=html)


async def _claim(db: AsyncSession) -> list[Notification]:
    stale = datetime.now(UTC) - RECLAIM_AFTER
    rows = list(
        (
            await db.scalars(
                select(Notification)
                .where(
                    or_(
                        Notification.email_status == "pending",
                        (Notification.email_status == "sending") & (Notification.emailed_at < stale),
                    )
                )
                .order_by(Notification.created_at)
                .limit(BATCH)
                .with_for_update(skip_locked=True)
            )
        ).all()
    )
    now = datetime.now(UTC)
    for n in rows:
        n.email_status, n.emailed_at = "sending", now  # emailed_at is the claim time until it is sent
        n.email_attempts += 1
    return rows


async def deliver(firm_id: uuid.UUID) -> int:
    """Send this firm's waiting e-mails. Returns how many went out."""
    if not mail.enabled():
        return 0
    async with tenant_session(firm_id) as db:
        claimed = await _claim(db)
        users = {
            u.id: u
            for u in (await db.scalars(select(User).where(User.id.in_({n.user_id for n in claimed})))).all()
        }
        jobs = [(n.id, n.email_attempts, compose(users[n.user_id], n)) for n in claimed if n.user_id in users]
    results: dict[uuid.UUID, tuple[str, str | None]] = {}
    for nid, attempts, message in jobs:
        try:
            await mail.send(message)
            results[nid] = ("sent", None)
        except mail.MailError as e:
            results[nid] = ("pending" if attempts < MAX_ATTEMPTS else "failed", str(e))
            log.warning("notification e-mail %s failed: %s", nid, e)
    sent = sum(1 for s, _ in results.values() if s == "sent")
    if results:
        async with tenant_session(firm_id) as db:
            for n in (await db.scalars(select(Notification).where(Notification.id.in_(list(results))))).all():
                n.email_status, n.email_error = results[n.id]
                n.emailed_at = datetime.now(UTC) if n.email_status == "sent" else None
    return sent


def send_soon(firm_id: uuid.UUID) -> None:
    """Start sending this firm's waiting e-mails in the background (called after a commit)."""
    task = asyncio.create_task(_deliver_logged(firm_id))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _deliver_logged(firm_id: uuid.UUID) -> int:
    try:
        return await deliver(firm_id)
    except Exception:
        log.exception("notification e-mails for firm %s failed", firm_id)
        return 0


async def flush() -> None:
    """Tests: wait for background sends to finish."""
    while _tasks:
        await asyncio.gather(*list(_tasks), return_exceptions=True)


async def sweep() -> int:
    """Every firm with e-mails waiting (worker): send them. A no-op when mail is off."""
    if not mail.enabled():
        return 0
    async with get_engine().begin() as conn:
        firms = [
            r[0] for r in (await conn.execute(text("SELECT firm_id FROM notification_mail_firms()"))).all()
        ]
    total = 0
    for firm_id in firms:
        total += await _deliver_logged(firm_id)
    return total
