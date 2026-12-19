"""Guest links: clients and the other side read a draft and comment, without an account (gap C4).

A lawyer on the matter (lead, partner or member) makes a link for one version of the draft, with a required
expiry of at most 30 days, and chooses whether the guest may comment. The guest sees only that version, read
only, plus the comments made through the same link and the firm's replies to them; never the firm's internal
comments, other versions, the matter or its documents. "Share the newest version" moves the link forward.

Security:
- The token is 32 random bytes, shown once; only its SHA-256 is stored. It travels in the ``X-Guest-Token``
  header, never in a URL the server logs (the console page keeps it after ``#``).
- The public endpoints run outside normal sign-in: a ``SECURITY DEFINER`` function finds the link's firm from the
  hash, then everything happens in that firm's ordinary RLS-scoped transaction.
- Expired, withdrawn and unknown links all get the same 404.
- A simple per-process limit (by address and link) stops scraping and comment floods.
- Views (at most one audit entry per link every 10 minutes) and comments are audited, with the guest's name.
"""

import hashlib
import secrets
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, date, datetime, timedelta, timezone
from datetime import time as dtime
from typing import Any, cast

from sqlalchemy import or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit
from app.core.errors import Forbidden, NotFound, TooManyRequests, Unprocessable
from app.core.models import Firm, User
from app.core.notify import notify
from app.core.permissions import EDIT_ROLES
from app.core.security import Principal
from app.db.session import get_engine, tenant_session
from app.modules.drafts.models import Draft, DraftComment, DraftGuestLink, DraftVersion
from app.modules.drafts.schemas import (
    DraftDetail,
    GuestComment,
    GuestCommentCreate,
    GuestLinkCreate,
    GuestLinkCreated,
    GuestLinkOut,
    GuestView,
    Person,
)

IST = timezone(timedelta(hours=5, minutes=30), "IST")  # no tz database needed (Windows)
MAX_DAYS = 30
VIEW_AUDIT_EVERY = timedelta(minutes=10)
NOT_FOUND = "This link has expired or been withdrawn. Ask the firm for a new one."

# (limit, window in seconds) per address and link
VIEW_LIMIT = (60, 60.0)
COMMENT_LIMIT = (10, 600.0)
_hits: dict[tuple[str, str, str], deque[float]] = defaultdict(deque)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def rate_limit(kind: str, address: str, token: str) -> None:
    """Sliding window in memory, per process: simple, and enough to stop a flood from one address."""
    limit, window = VIEW_LIMIT if kind == "view" else COMMENT_LIMIT
    key = (kind, address, _hash(token)[:16])
    now = time.monotonic()
    q = _hits[key]
    while q and q[0] <= now - window:
        q.popleft()
    if len(q) >= limit:
        raise TooManyRequests("Too many requests from this address. Wait a few minutes, then try again.")
    q.append(now)
    if len(_hits) > 10_000:  # forget idle entries so memory stays small
        for k in [k for k, v in _hits.items() if not v or v[-1] <= now - 600]:
            _hits.pop(k, None)


def reset_limits() -> None:
    """Tests: start every window afresh."""
    _hits.clear()


def _guest_principal(firm_id: uuid.UUID) -> Principal:
    """The audit trail needs a principal; a guest has no user id, so the event's actor is empty."""
    return Principal(user_id=cast(uuid.UUID, None), firm_id=firm_id, role="client", email="")


def _active(link: DraftGuestLink, now: datetime | None = None) -> bool:
    return link.revoked_at is None and link.expires_at > (now or datetime.now(UTC))


def link_out(link: DraftGuestLink, names: dict[uuid.UUID, str]) -> GuestLinkOut:
    def person(uid: uuid.UUID) -> Person:
        return Person(id=uid, name=names.get(uid, "Unknown user"))

    return GuestLinkOut(
        id=link.id,
        label=link.label,
        version_no=link.version_no,
        can_comment=link.can_comment,
        expires_at=link.expires_at,
        revoked_at=link.revoked_at,
        revoked_by=person(link.revoked_by) if link.revoked_by else None,
        created_by=person(link.created_by),
        created_at=link.created_at,
        views=link.views,
        last_seen_at=link.last_seen_at,
        active=_active(link),
    )


async def links_for(db: AsyncSession, draft_id: uuid.UUID) -> list[DraftGuestLink]:
    return list(
        (
            await db.scalars(
                select(DraftGuestLink)
                .where(DraftGuestLink.draft_id == draft_id)
                .order_by(DraftGuestLink.created_at.desc())
            )
        ).all()
    )


# --------------------------------------------------------------------------- the lawyer's side


def _svc() -> Any:
    from app.modules.drafts import service  # the service builds on this module; import late to avoid a cycle

    return service


def _expiry(on: date) -> datetime:
    today = datetime.now(IST).date()
    if on < today:
        raise Unprocessable("Choose an expiry date from today onwards")
    if on > today + timedelta(days=MAX_DAYS):
        raise Unprocessable(f"A guest link can last at most {MAX_DAYS} days")
    return datetime.combine(on, dtime(23, 59, 59), IST).astimezone(UTC)


async def create_link(
    db: AsyncSession, p: Principal, draft_id: uuid.UUID, body: GuestLinkCreate
) -> GuestLinkCreated:
    svc = _svc()
    draft, role = await svc._draft(db, p, draft_id)
    if role not in EDIT_ROLES or p.role in ("client", "paralegal"):
        raise Forbidden("Only lawyers who edit this matter can share a draft outside the firm")
    token = secrets.token_urlsafe(32)
    link = DraftGuestLink(
        firm_id=p.firm_id,
        matter_id=draft.matter_id,
        draft_id=draft.id,
        token_hash=_hash(token),
        label=body.label.strip(),
        version_no=draft.current_version_no,
        can_comment=body.can_comment,
        expires_at=_expiry(body.expires_on),
        created_by=p.user_id,
    )
    db.add(link)
    await db.flush()
    await db.refresh(link)
    await svc._audit(
        db,
        p,
        "draft.guest_link_created",
        draft,
        {
            "link_id": str(link.id),
            "label": link.label,
            "version_no": link.version_no,
            "can_comment": link.can_comment,
            "expires_at": link.expires_at.isoformat(),
        },
    )
    svc._changed(db, draft, p, "details")
    names = dict((await db.execute(select(User.id, User.name).where(User.id == p.user_id))).all())
    return GuestLinkCreated(link=link_out(link, names), token=token, path=f"/guest/{token}")


async def _link(db: AsyncSession, draft: Draft, link_id: uuid.UUID) -> DraftGuestLink:
    link = await db.get(DraftGuestLink, link_id)
    if link is None or link.draft_id != draft.id:
        raise NotFound("Guest link not found")
    return link


async def revoke_link(db: AsyncSession, p: Principal, draft_id: uuid.UUID, link_id: uuid.UUID) -> DraftDetail:
    svc = _svc()
    draft, role = await svc._draft(db, p, draft_id)
    if role not in EDIT_ROLES:
        raise Forbidden("Only lawyers who edit this matter can withdraw a guest link")
    link = await _link(db, draft, link_id)
    if link.revoked_at is None:
        link.revoked_at, link.revoked_by = datetime.now(UTC), p.user_id
        await db.flush()
        await svc._audit(
            db, p, "draft.guest_link_revoked", draft, {"link_id": str(link.id), "label": link.label}
        )
        svc._changed(db, draft, p, "details")
    return cast(DraftDetail, await svc.detail(db, p, draft_id))


async def share_latest(
    db: AsyncSession, p: Principal, draft_id: uuid.UUID, link_id: uuid.UUID
) -> DraftDetail:
    svc = _svc()
    draft, role = await svc._draft(db, p, draft_id)
    if role not in EDIT_ROLES or p.role in ("client", "paralegal"):
        raise Forbidden("Only lawyers who edit this matter can change what a guest sees")
    link = await _link(db, draft, link_id)
    if not _active(link):
        raise Unprocessable("This link has expired or been withdrawn. Make a new one.")
    if link.version_no != draft.current_version_no:
        old, link.version_no = link.version_no, draft.current_version_no
        await db.flush()
        await svc._audit(
            db,
            p,
            "draft.guest_link_updated",
            draft,
            {"link_id": str(link.id), "from_version": old, "version_no": link.version_no},
        )
        svc._changed(db, draft, p, "details")
    return cast(DraftDetail, await svc.detail(db, p, draft_id))


# --------------------------------------------------------------------------- the guest's side (no sign-in)


async def _firm_of(token: str) -> tuple[uuid.UUID, uuid.UUID]:
    if not token or len(token) > 200:
        raise NotFound(NOT_FOUND)
    async with get_engine().begin() as conn:
        row = (
            await conn.execute(text("SELECT link_id, firm_id FROM guest_link_firm(:h)"), {"h": _hash(token)})
        ).first()
    if row is None:
        raise NotFound(NOT_FOUND)
    return row[0], row[1]


async def _open(db: AsyncSession, link_id: uuid.UUID) -> tuple[DraftGuestLink, Draft]:
    link = await db.get(DraftGuestLink, link_id, with_for_update=True)
    if link is None or not _active(link):
        raise NotFound(NOT_FOUND)
    draft = await db.get(Draft, link.draft_id)
    if draft is None:
        raise NotFound(NOT_FOUND)
    return link, draft


async def _view(db: AsyncSession, link: DraftGuestLink, draft: Draft) -> GuestView:
    version = await db.scalar(
        select(DraftVersion).where(
            DraftVersion.draft_id == draft.id, DraftVersion.version_no == link.version_no
        )
    )
    firm = await db.get(Firm, link.firm_id)
    own = select(DraftComment.id).where(
        DraftComment.guest_link_id == link.id, DraftComment.parent_id.is_(None)
    )
    comments = (
        await db.scalars(
            select(DraftComment)
            .where(
                DraftComment.draft_id == draft.id,
                or_(DraftComment.guest_link_id == link.id, DraftComment.parent_id.in_(own)),
            )
            .order_by(DraftComment.created_at)
        )
    ).all()
    authors = {c.author_id for c in comments if c.author_id}
    names = (
        dict((await db.execute(select(User.id, User.name).where(User.id.in_(authors)))).all())
        if authors
        else {}
    )
    firm_name = firm.name if firm else "The firm"
    return GuestView(
        title=draft.title,
        firm_name=firm_name,
        label=link.label,
        version_no=link.version_no,
        content=version.content if version else "",
        can_comment=link.can_comment,
        expires_at=link.expires_at,
        comments=[
            GuestComment(
                id=c.id,
                parent_id=c.parent_id,
                author_name=c.guest_name
                if c.author_id is None
                else f"{names.get(c.author_id, 'The firm')} ({firm_name})",
                from_firm=c.author_id is not None,
                body=c.body,
                quote=c.quote,
                created_at=c.created_at,
            )
            for c in comments
        ],
    )


async def guest_view(token: str, address: str) -> GuestView:
    rate_limit("view", address, token)
    link_id, firm_id = await _firm_of(token)
    async with tenant_session(firm_id) as db:
        link, draft = await _open(db, link_id)
        now = datetime.now(UTC)
        if link.last_seen_at is None or link.last_seen_at < now - VIEW_AUDIT_EVERY:
            await audit.record(
                db,
                _guest_principal(firm_id),
                "draft.guest_view",
                "draft",
                draft.id,
                draft.matter_id,
                {"link_id": str(link.id), "label": link.label, "version_no": link.version_no},
            )
        link.views += 1
        link.last_seen_at = now
        return await _view(db, link, draft)


async def guest_comment(token: str, address: str, body: GuestCommentCreate) -> GuestView:
    rate_limit("comment", address, token)
    link_id, firm_id = await _firm_of(token)
    async with tenant_session(firm_id) as db:
        link, draft = await _open(db, link_id)
        if not link.can_comment:
            raise Forbidden("This link lets you read the draft, not comment on it")
        name = " ".join(body.name.split())[:100]
        if not name:
            raise Unprocessable("Give your name, so the firm knows who wrote the comment")
        parent = None
        if body.parent_id is not None:
            parent = await db.get(DraftComment, body.parent_id)
            if parent is not None and parent.parent_id is not None:
                parent = await db.get(DraftComment, parent.parent_id)  # replies stay one level deep
            # only threads this link started: never the firm's internal comments
            if parent is None or parent.draft_id != draft.id or parent.guest_link_id != link.id:
                raise NotFound("Comment not found")
        comment = DraftComment(
            firm_id=firm_id,
            matter_id=draft.matter_id,
            draft_id=draft.id,
            version_no=link.version_no,
            author_id=None,
            guest_link_id=link.id,
            guest_name=name,
            body=body.body.strip(),
            quote=(body.quote or "").strip()[:2000] or None,
            parent_id=parent.id if parent else None,
        )
        db.add(comment)
        await db.flush()
        await audit.record(
            db,
            _guest_principal(firm_id),
            "draft.guest_comment",
            "draft",
            draft.id,
            draft.matter_id,
            {
                "link_id": str(link.id),
                "guest": name,
                "comment_id": str(comment.id),
                "chars": len(comment.body),
            },
        )
        from app.modules.drafts.approvals import draft_link
        from app.modules.drafts.service import draft_changed_by_guest

        await notify(
            db,
            firm_id,
            {link.created_by, draft.created_by},
            "draft.guest_comment",
            f"{name} ({link.label}) commented on “{draft.title}”",
            comment.body[:500],
            draft_link(draft),
        )
        draft_changed_by_guest(db, draft)
        return await _view(db, link, draft)
