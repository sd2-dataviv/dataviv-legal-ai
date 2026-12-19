"""Tell people about something: one in-app notification per person, plus a short e-mail when mail is set up (C5).

Any module may call ``notify`` inside its own transaction. The notification exists only if that transaction
commits. E-mail never holds up the request: the rows are marked ``pending``, a background task sends them once
the transaction has committed, and the worker's sweep retries anything that failed (``modules.notifications.mailer``).

Kinds in use (``kind`` is free text, so other modules can add their own):

| kind                       | who gets it                                                    |
|----------------------------|----------------------------------------------------------------|
| draft.review_requested     | each approver of a draft                                       |
| draft.review_withdrawn     | approvers who had not decided yet                              |
| draft.approved             | whoever asked for approval                                     |
| draft.changes_requested    | whoever asked for approval                                     |
| draft.comment              | the draft's author and earlier commenters                      |
| draft.comment_reply        | everyone in the comment thread                                 |
| draft.mention              | people named with @Name in a comment                           |
| draft.guest_comment        | the lawyer who made the guest link, and the draft's author     |
| workflow.approval_requested| leads and partners who may approve a workflow step             |
| workflow.approved / workflow.rejected | whoever started the run                             |
"""

import uuid
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import mail
from app.core.models import User
from app.db.session import after_commit


async def notify(
    db: AsyncSession,
    firm_id: uuid.UUID,
    user_ids: Iterable[uuid.UUID],
    kind: str,
    title: str,
    body: str | None = None,
    link: str | None = None,
    *,
    email: bool = True,
) -> None:
    """Store one notification per active user in ``user_ids`` (duplicates and inactive users are skipped).

    ``link`` is a console path such as ``/matters/<id>/drafts/<id>``; the bell and the e-mail open it.
    With ``email`` (and mail set up), a short e-mail copy goes out after the transaction commits."""
    from app.modules.notifications.models import Notification  # the model lives with its module

    wanted = {u for u in user_ids if u is not None}
    if not wanted:
        return
    rows = (
        await db.execute(
            select(User.id, User.email).where(
                User.id.in_(wanted), User.firm_id == firm_id, User.is_active.is_(True)
            )
        )
    ).all()
    if not rows:
        return
    send = email and mail.enabled()
    title = " ".join(title.split())[:300] or kind
    body = (body or "").strip()[:4000] or None
    link = (link or "").strip()[:500] or None
    pending = False
    for uid, address in rows:
        by_mail = send and bool(address)
        pending = pending or by_mail
        db.add(
            Notification(
                firm_id=firm_id,
                user_id=uid,
                kind=kind[:60],
                title=title,
                body=body,
                link=link,
                email_status="pending" if by_mail else "none",
            )
        )
    await db.flush()
    if pending:

        async def kick() -> None:
            from app.modules.notifications.mailer import send_soon

            send_soon(firm_id)

        after_commit(db, kick)
