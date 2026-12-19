"""Daily reminder e-mails (CTR-12).

From `reminder_hour` (India time), each person gets at most one digest a day of the open deadlines that are overdue
or inside their reminder window (due date minus `remind_days`). A deadline goes to the person it is assigned to;
an unassigned one goes to the matter's leads, and so does one whose assignee can no longer act on it: walled
off, taken off the matter or deactivated (gap B2). A date the model read and nobody has checked says so (gap B11).
A failed send is recorded and tried again at the next sweep that day.
"""

import logging
import uuid
from collections import defaultdict
from datetime import date, datetime
from html import escape

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import mail
from app.core.config import get_settings
from app.core.models import User
from app.core.permissions import user_matter_role
from app.db.session import get_engine, tenant_session
from app.modules.contracts.dates import IST
from app.modules.contracts.models import Contract, Deadline, ReminderSend
from app.modules.matters.models import Matter, MatterMember

log = logging.getLogger("dataviv.reminders")

KIND = {
    "expiry": "Contract ends",
    "renewal_notice": "Last day to give notice",
    "payment": "Payment",
    "obligation": "Obligation",
    "hearing": "Hearing",
    "filing": "Filing",
    "reply": "Reply",
    "limitation": "Limitation",
    "other": "Deadline",
}


def _day(d: date) -> str:
    return f"{d.day} {d:%b %Y}"


def _when(d: date, on: date) -> str:
    n = (d - on).days
    if n == 0:
        return "today"
    if n == 1:
        return "tomorrow"
    return f"in {n} days" if n > 0 else f"{-n} day{'s' if n < -1 else ''} overdue"


Item = tuple[Deadline, str, str | None]  # deadline, matter title, contract title


def _what(d: Deadline, contract: str | None) -> tuple[str, str | None]:
    """The deadline's name with its kind in front, and its contract, without saying either twice."""
    kind = KIND.get(d.kind, "Deadline")
    what = d.title if d.title.lower().startswith(kind.lower()) else f"{kind}: {d.title}"
    return what, (contract if contract and contract.lower() not in d.title.lower() else None)


def _link(url: str | None) -> str | None:
    """The console's address: DATAVIV_APP_URL is the app's address, given with or without /ui."""
    url = (url or "").rstrip("/")
    if not url:
        return None
    return url + "/" if url.endswith("/ui") else url + "/ui/"


def compose(to: User, items: list[Item], on: date) -> mail.Mail:
    overdue = [i for i in items if i[0].due_date < on]
    soon = [i for i in items if i[0].due_date >= on]
    n = len(items)
    subject = f"{n} deadline{'s' if n != 1 else ''} need{'s' if n == 1 else ''} you"
    if overdue:
        subject += f": {len(overdue)} overdue"
    link = _link(get_settings().app_url)

    def line(i: Item) -> str:
        d, matter, contract = i
        what, of = _what(d, contract)
        about = f" ({of})" if of else ""
        unchecked = " [NOT CHECKED: read by AI from the document]" if d.confirmed_by is None else ""
        return f"- {_day(d.due_date)}, {_when(d.due_date, on)}: {what}{about}{unchecked}. Matter: {matter}"

    def row(i: Item) -> str:
        d, matter, contract = i
        what, of = _what(d, contract)
        return (
            f"<tr><td style='padding:4px 12px 4px 0;white-space:nowrap'><b>{_day(d.due_date)}</b><br>"
            f"<span style='color:#5e6878'>{escape(_when(d.due_date, on))}</span></td>"
            f"<td style='padding:4px 0'>{escape(what)}"
            + (f" <span style='color:#5e6878'>({escape(of)})</span>" if of else "")
            + (
                " <span style='color:#8a4b00;background:#fff3d6;padding:0 4px;border-radius:3px'>"
                "Not checked: read by AI</span>"
                if d.confirmed_by is None
                else ""
            )
            + f"<br><span style='color:#5e6878'>{escape(matter)}</span></td></tr>"
        )

    def rows(group: list[Item]) -> str:
        return "".join(row(i) for i in group)

    parts_text = [f"Dear {to.name},", ""]
    parts_html = [f"<p>Dear {escape(to.name)},</p>"]
    for label, group in (("Overdue", overdue), ("Coming up", soon)):
        if group:
            parts_text += [f"{label}:", *(line(i) for i in group), ""]
            parts_html.append(
                f"<h3 style='color:#142640;margin:16px 0 6px'>{label}</h3><table style='border-collapse:collapse'>"
                f"{rows(group)}</table>"
            )
    unchecked = sum(1 for d, _, _ in items if d.confirmed_by is None)
    if unchecked:
        warn = (
            f"{unchecked} of these date{'s were' if unchecked != 1 else ' was'} read from a document by AI and "
            "nobody has checked {} against the document yet. Check before relying on {}.".format(
                *(("them", "them") if unchecked != 1 else ("it", "it"))
            )
        )
        parts_text += [warn, ""]
        parts_html.append(f"<p style='color:#8a4b00'>{escape(warn)}</p>")
    tail = "Open Contracts & deadlines in Dataviv AI OS to mark them done, change the date or assign them."
    parts_text += [
        tail + (f" {link}" if link else ""),
        "",
        "You get this e-mail once a day while deadlines need you.",
    ]
    parts_html.append(
        f"<p style='margin-top:16px'>{escape(tail)}"
        + (f" <a href='{escape(link)}'>Open Dataviv AI OS</a>" if link else "")
        + "</p><p style='color:#5e6878;font-size:12px'>You get this e-mail once a day while deadlines need you.</p>"
    )
    return mail.Mail(
        to=to.email,
        subject=subject,
        text="\n".join(parts_text),
        html="<div style='font-family:Segoe UI,Arial,sans-serif;font-size:14px;color:#1b2433'>"
        + "".join(parts_html)
        + "</div>",
    )


async def due_items(db: AsyncSession, on: date) -> dict[uuid.UUID, list[Item]]:
    """Recipient → the deadlines that need them today."""
    rows = (
        await db.execute(
            select(Deadline, Matter.title, Contract.title)
            .join(Matter, Matter.id == Deadline.matter_id)
            .outerjoin(Contract, (Contract.id == Deadline.contract_id) & Contract.deleted_at.is_(None))
            .where(
                Deadline.status == "open",
                Deadline.due_date - Deadline.remind_days <= on,
                Matter.status != "closed",  # a closed matter's dates need nobody (gap C22)
            )
            .order_by(Deadline.due_date)
        )
    ).all()
    if not rows:
        return {}
    matters = {d.matter_id for d, _, _ in rows}
    leads: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for mid, uid in (
        await db.execute(
            select(MatterMember.matter_id, MatterMember.user_id).where(
                MatterMember.matter_id.in_(matters), MatterMember.matter_role == "lead"
            )
        )
    ).all():
        leads[mid].append(uid)
    people = {d.assigned_to for d, _, _ in rows if d.assigned_to} | {u for us in leads.values() for u in us}
    active = set(
        (await db.scalars(select(User.id).where(User.id.in_(list(people)), User.is_active.is_(True)))).all()
    )
    out: dict[uuid.UUID, list[Item]] = defaultdict(list)
    allowed: dict[tuple[uuid.UUID, uuid.UUID], bool] = {}

    async def can_act(uid: uuid.UUID, matter_id: uuid.UUID) -> bool:
        key = (uid, matter_id)
        if (
            key not in allowed
        ):  # someone walled off, taken off the matter or deactivated gets nothing about it
            allowed[key] = uid in active and await user_matter_role(db, uid, matter_id) is not None
        return allowed[key]

    for d, matter, contract in rows:
        to = [d.assigned_to] if d.assigned_to and await can_act(d.assigned_to, d.matter_id) else []
        if not to:  # unassigned, or the assignee cannot act: the matter's leads (gap B2)
            to = [uid for uid in leads.get(d.matter_id, []) if await can_act(uid, d.matter_id)]
        for uid in to:
            out[uid].append((d, matter, contract))
    return out


async def _firm(firm_id: uuid.UUID, on: date) -> int:
    sent = 0
    async with tenant_session(firm_id) as db:
        due = await due_items(db, on)
        if not due:
            return 0
        done = {
            r.user_id: r
            for r in (await db.scalars(select(ReminderSend).where(ReminderSend.sent_on == on))).all()
        }
        users = {
            u.id: u
            for u in (
                await db.scalars(select(User).where(User.id.in_(list(due)), User.is_active.is_(True)))
            ).all()
        }
        for uid, items in due.items():
            user = users.get(uid)
            record = done.get(uid)
            if user is None or not user.email or (record is not None and record.status == "sent"):
                continue
            status, error = "sent", None
            try:
                await mail.send(compose(user, items, on))
                sent += 1
            except mail.MailError as e:
                status, error = "failed", str(e)
                log.warning("reminder to user %s failed: %s", uid, error)
            if record is None:
                db.add(
                    ReminderSend(
                        firm_id=firm_id,
                        user_id=uid,
                        sent_on=on,
                        deadlines=len(items),
                        status=status,
                        error=error,
                    )
                )
            else:
                record.status, record.error, record.deadlines = status, error, len(items)
    return sent


async def send_due_reminders(now: datetime | None = None) -> int:
    """One sweep over every firm with open deadlines. Returns how many e-mails went out."""
    if not mail.enabled():
        return 0
    local = (now or datetime.now(IST)).astimezone(IST)
    if local.hour < get_settings().reminder_hour:
        return 0
    async with get_engine().begin() as conn:
        firms = [r[0] for r in (await conn.execute(text("SELECT firm_id FROM reminder_firms()"))).all()]
    total = 0
    for firm_id in firms:
        try:
            total += await _firm(firm_id, local.date())
        except Exception:
            log.exception("reminders for firm %s failed", firm_id)
    return total
