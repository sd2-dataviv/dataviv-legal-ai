"""Contract register and deadlines (CTR-01..CTR-08). No HTTP here.

Both belong to a matter and follow its permissions: members read, lead/partner/member roles change, others
get 404. The firm-wide lists are the same rows over every matter the caller can open, nothing more.

A contract's end date and last day to give notice are deadlines kept in step with the contract (sync.py);
they are changed on the contract, not on the deadline.
"""

import re
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal, cast

from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit
from app.core.config import get_settings
from app.core.errors import Conflict, Forbidden, NotFound, Unprocessable
from app.core.models import Job, User
from app.core.notify import notify
from app.core.permissions import (
    EDIT_ROLES,
    MANAGER_ROLES,
    REGISTER_ADMIN,
    closed_matter_ids,
    matter_is_closed,
    matter_role,
    register_role,
    register_roles,
    require_matter_access,
    require_matter_open,
    require_register_access,
    user_matter_role,
)
from app.core.security import Principal
from app.core.storage import get_storage
from app.modules.contracts import lifecycle
from app.modules.contracts.calendar import build_ics
from app.modules.contracts.dates import State, contract_state, today
from app.modules.contracts.models import Contract, ContractEvent, ContractShare, Deadline, DeadlineScan
from app.modules.contracts.schemas import (
    Access,
    BulkScanOut,
    ContractCreate,
    ContractDetail,
    ContractOut,
    ContractPatch,
    ContractType,
    DeadlineCreate,
    DeadlineOut,
    DeadlinePatch,
    EndIn,
    EventKind,
    EventOut,
    Evidence,
    Kind,
    NoticeUnit,
    Person,
    Renewal,
    RenewIn,
    ScanIn,
    ScanJob,
    ScanProblem,
    ScanStatus,
    ShareIn,
    ShareOut,
    Stage,
    Status,
    Summary,
    Urgency,
)
from app.modules.contracts.summary import build_summary
from app.modules.contracts.sync import REMIND_DAYS, ends_on, needed_notice, sync_contract_deadlines
from app.modules.drafts.models import Draft
from app.modules.matters.models import EthicalWall, Matter
from app.modules.review.xlsx import build_xlsx
from app.modules.vault.models import Chunk, Document, DocumentVersion

JOB_KIND = "deadline_scan"
ACTIVE = ("queued", "running")
READABLE = ("indexed", "partial")
# Contract columns → the evidence entry that backs them
EVIDENCE_KEY = {"notice_count": "notice", "notice_unit": "notice"}
READ_FIELDS = (
    "parties",
    "value",
    "effective_date",
    "expiry_date",
    "term",
    "renewal",
    "notice_count",
    "notice_unit",
)
RENEWAL_LABEL = {"auto": "Automatic", "option": "By agreement", "none": "No renewal"}

# --------------------------------------------------------------------------- access


async def _roles(db: AsyncSession, p: Principal, matter_id: uuid.UUID | None) -> dict[uuid.UUID, str]:
    """The matters in view and the caller's role on each: one matter, or every one they can open.
    Firm admins also read every other matter's register (role REGISTER_ADMIN), unless walled."""
    if matter_id is not None:
        return {matter_id: await require_register_access(db, p, matter_id)}
    return await register_roles(db, p)


async def shares_for(
    db: AsyncSession, p: Principal, roles: dict[uuid.UUID, str]
) -> dict[uuid.UUID, ContractShare]:
    """Contracts shared with the caller, still in date, on matters they do not otherwise see (and are not
    walled from)."""
    rows = (
        await db.scalars(
            select(ContractShare).where(
                ContractShare.user_id == p.user_id,
                or_(ContractShare.expires_on.is_(None), ContractShare.expires_on >= today()),
            )
        )
    ).all()
    if not rows:
        return {}
    walled = set(
        (await db.scalars(select(EthicalWall.matter_id).where(EthicalWall.user_id == p.user_id))).all()
    )
    return {s.contract_id: s for s in rows if s.matter_id not in roles and s.matter_id not in walled}


async def _shared(db: AsyncSession, p: Principal, roles: dict[uuid.UUID, str]) -> set[uuid.UUID]:
    return set(await shares_for(db, p, roles))


async def _is_shared(db: AsyncSession, p: Principal, c: Contract) -> bool:
    return c.id in await _shared(db, p, {})


async def _edit_matter(db: AsyncSession, p: Principal, matter_id: uuid.UUID) -> None:
    role = await require_register_access(db, p, matter_id)
    if role == REGISTER_ADMIN:
        raise Forbidden(
            "Administrators can read every matter's contracts and deadlines. To change them, ask the matter lead "
            "to add you to the matter"
        )
    if role not in EDIT_ROLES:
        raise Forbidden("Viewers on this matter can read contracts and deadlines, but not change them")
    await require_matter_open(db, matter_id)


async def _contract(
    db: AsyncSession, p: Principal, contract_id: uuid.UUID, *, edit: bool = False
) -> Contract:
    c = await db.get(Contract, contract_id)
    if c is None or c.deleted_at is not None:
        raise NotFound("Contract not found")
    if await register_role(db, p, c.matter_id) is None and await _is_shared(db, p, c):
        if edit:
            raise Forbidden("This contract was shared with you to read. Ask its matter lead to change it")
        return c
    try:
        await (_edit_matter if edit else require_register_access)(db, p, c.matter_id)
    except NotFound:
        raise NotFound("Contract not found") from None
    return c


def _opens_documents(role: str | None) -> bool:
    """Only people on the matter open its documents; admins and people a contract is shared with see quotes only."""
    return role is not None and role != REGISTER_ADMIN


def _access(role: str | None) -> Access:
    if role is None:
        return "shared"
    if role == REGISTER_ADMIN:
        return "firm_admin"
    return "edit" if role in EDIT_ROLES else "read"


async def _deadline_for_edit(db: AsyncSession, p: Principal, deadline_id: uuid.UUID) -> Deadline:
    d = await db.get(Deadline, deadline_id)
    if d is None:
        raise NotFound("Deadline not found")
    try:
        await _edit_matter(db, p, d.matter_id)
    except NotFound:
        raise NotFound("Deadline not found") from None
    return d


async def _names(db: AsyncSession, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    real = [i for i in ids if i]
    if not real:
        return {}
    return {r[0]: r[1] for r in (await db.execute(select(User.id, User.name).where(User.id.in_(real)))).all()}


def _person(uid: uuid.UUID | None, names: dict[uuid.UUID, str]) -> Person | None:
    return Person(id=uid, name=names.get(uid, "Unknown user")) if uid else None


async def _matter_document(db: AsyncSession, matter_id: uuid.UUID, document_id: uuid.UUID) -> Document:
    doc = await db.get(Document, document_id)
    if doc is None or doc.matter_id != matter_id or doc.deleted_at is not None:
        raise NotFound("That document is not in this matter")
    return doc


# --------------------------------------------------------------------------- output


def _state(c: Contract, stage: str | None = None) -> State:
    return contract_state(
        c.expiry_date,
        c.renewal,
        c.terminated_on,
        today(),
        get_settings().contract_expiring_days,
        stage or c.stage,
    )


async def _contracts_out(
    db: AsyncSession,
    roles: dict[uuid.UUID, str],
    stmt: Select[Any],
    shares: dict[uuid.UUID, ContractShare] | None = None,
) -> list[ContractOut]:
    rows: list[tuple[Contract, str, str | None, str]] = [
        (r[0], r[1], r[2], r[3]) for r in await db.execute(stmt)
    ]
    shares = shares or {}
    stage = await lifecycle.stages(db, [c for c, _, _, _ in rows])
    names = await _names(db, {x for c, _, _, _ in rows for x in (c.confirmed_by, c.owner_id)})
    cited = {
        uuid.UUID(e["chunk_id"])
        for c, _, _, _ in rows
        for e in (c.evidence or {}).values()
        if e and e.get("chunk_id")
    }
    # Passages are replaced when a document is uploaded again: only link to those that still exist
    live = set((await db.scalars(select(Chunk.id).where(Chunk.id.in_(cited)))).all()) if cited else set()
    closed = await closed_matter_ids(db, {c.matter_id for c, _, _, _ in rows})
    now = today()
    out = []
    for c, matter_title, document_title, client in rows:
        role = roles.get(c.matter_id)
        opens = _opens_documents(role)
        share = shares.get(c.id) if role is None else None
        file_ok = opens or bool(share and share.can_open_document)
        evidence = {}
        for k, e in (c.evidence or {}).items():
            item = Evidence.model_validate(e)
            if item.chunk_id not in live or not opens:
                item.chunk_id = None
            evidence[k] = item
        end = ends_on(c)
        out.append(
            ContractOut(
                id=c.id,
                matter_id=c.matter_id,
                matter_title=matter_title,
                document_id=c.document_id if document_title and file_ok else None,
                document_title=document_title,
                title=c.title,
                parties=c.parties,
                value=c.value,
                effective_date=c.effective_date,
                expiry_date=c.expiry_date,
                term=c.term,
                renewal=cast(Renewal | None, c.renewal),
                notice_count=c.notice_count,
                notice_unit=cast(NoticeUnit | None, c.notice_unit),
                notice_deadline=needed_notice(c),
                terminated_on=c.terminated_on,
                notes=c.notes,
                state=_state(c, stage[c.id]),
                stage=cast(Stage, stage[c.id]),
                draft_id=c.draft_id if opens else None,
                contract_type=cast(ContractType | None, c.contract_type),
                owner=_person(c.owner_id, names),
                department=c.department,
                counterparty=c.counterparty,
                client=client,
                amount=c.amount,
                currency=c.currency,
                signed_on=c.signed_on,
                ends_on=end,
                days_left=(end - now).days if end else None,
                evidence=evidence,
                confirmed_by=_person(c.confirmed_by, names),
                confirmed_at=c.confirmed_at,
                updated_at=c.updated_at,
                can_edit=role in EDIT_ROLES and c.matter_id not in closed,
                access=_access(role),
                shared_until=share.expires_on if share else None,
                can_open_document=file_ok and document_title is not None,
            )
        )
    return out


def _contract_query() -> Select[Any]:
    return cast(
        "Select[Any]",
        select(Contract, Matter.title, Document.title, Matter.client_name)
        .join(Matter, Matter.id == Contract.matter_id)
        .outerjoin(Document, (Document.id == Contract.document_id) & Document.deleted_at.is_(None))
        .where(Contract.deleted_at.is_(None)),
    )


def _urgency(d: Deadline, now: date) -> Urgency:
    if d.status != "open":
        return "closed"
    left = (d.due_date - now).days
    return "overdue" if left < 0 else "soon" if left <= d.remind_days else "later"


def _deadline_scope(roles: dict[uuid.UUID, str], shared: set[uuid.UUID]) -> Any:
    if shared:
        return or_(Deadline.matter_id.in_(list(roles)), Deadline.contract_id.in_(list(shared)))
    return Deadline.matter_id.in_(list(roles))


async def _deadlines_out(
    db: AsyncSession, roles: dict[uuid.UUID, str], *where: Any, shared: set[uuid.UUID] | None = None
) -> list[DeadlineOut]:
    rows = (
        await db.execute(
            select(Deadline, Matter.title, Document.title, Contract.title)
            .join(Matter, Matter.id == Deadline.matter_id)
            .outerjoin(Document, (Document.id == Deadline.document_id) & Document.deleted_at.is_(None))
            .outerjoin(Contract, (Contract.id == Deadline.contract_id) & Contract.deleted_at.is_(None))
            .where(_deadline_scope(roles, shared or set()), *where)
            .order_by(Deadline.due_date, Deadline.created_at)
        )
    ).all()
    names = await _names(db, {x for d, _, _, _ in rows for x in (d.assigned_to, d.confirmed_by, d.closed_by)})
    closed = await closed_matter_ids(db, {d.matter_id for d, _, _, _ in rows})
    now = today()
    return [
        DeadlineOut(
            id=d.id,
            matter_id=d.matter_id,
            matter_title=matter_title,
            contract_id=d.contract_id if contract_title else None,
            contract_title=contract_title,
            document_id=d.document_id
            if document_title and _opens_documents(roles.get(d.matter_id))
            else None,
            document_title=document_title,
            kind=cast(Kind, d.kind),
            title=d.title,
            due_date=d.due_date,
            days_left=(d.due_date - now).days,
            urgency=_urgency(d, now),
            remind_days=d.remind_days,
            notes=d.notes,
            source=cast(Literal["person", "document", "contract"], d.source),
            status=cast(Status, d.status),
            assigned_to=_person(d.assigned_to, names),
            quote=d.quote,
            chunk_id=d.chunk_id if _opens_documents(roles.get(d.matter_id)) else None,
            page_from=d.page_from,
            page_to=d.page_to,
            verified=d.verified,
            flag=d.flag,
            confirmed_by=_person(d.confirmed_by, names),
            closed_by=_person(d.closed_by, names),
            closed_at=d.closed_at,
            can_edit=roles.get(d.matter_id) in EDIT_ROLES and d.matter_id not in closed,
        )
        for d, matter_title, document_title, contract_title in rows
    ]


# --------------------------------------------------------------------------- contracts


@dataclass(frozen=True)
class ContractFilter:
    """What the Contracts list and its saved views can filter on (gap C16). Empty = everything."""

    state: State | None = None
    q: str | None = None
    stage: Stage | None = None
    contract_type: ContractType | None = None
    owner_id: uuid.UUID | None = None
    mine: bool = False  # looked after by me
    client: str | None = None
    department: str | None = None
    ends_from: date | None = None
    ends_to: date | None = None
    shared: bool = False  # only those shared with me
    min_amount: Decimal | None = None
    max_amount: Decimal | None = None
    unchecked: bool = False  # terms read by the model and not checked by a person
    ending: bool = (
        False  # ending soon, or past an automatic renewal: what the "end soon" tile counts (gap B9)
    )


def _keep(c: ContractOut, f: ContractFilter, me: uuid.UUID) -> bool:
    if f.state and c.state != f.state:
        return False
    if f.ending and c.state not in ("expiring", "check_renewal"):
        return False
    if f.stage and c.stage != f.stage:
        return False
    if f.ends_from and (c.ends_on is None or c.ends_on < f.ends_from):
        return False
    if f.ends_to and (c.ends_on is None or c.ends_on > f.ends_to):
        return False
    if f.shared and c.access != "shared":
        return False
    if f.mine and (c.owner is None or c.owner.id != me):
        return False
    return not (f.unchecked and c.confirmed_by is not None)


async def list_contracts(
    db: AsyncSession,
    p: Principal,
    matter_id: uuid.UUID | None,
    state: State | None = None,
    q: str | None = None,
    f: ContractFilter | None = None,
) -> list[ContractOut]:
    """Soonest end first; contracts without an end date last."""
    f = replace(f or ContractFilter(), state=state or (f.state if f else None), q=q or (f.q if f else None))
    roles = await _roles(db, p, matter_id)
    shares = await shares_for(db, p, roles) if matter_id is None else {}
    if f.shared:
        roles = {}
    if not roles and not shares:
        return []
    stmt = _contract_query().where(
        or_(Contract.matter_id.in_(list(roles)), Contract.id.in_(list(shares)))
        if shares
        else Contract.matter_id.in_(list(roles))
    )
    if f.q and f.q.strip():
        stmt = stmt.where(
            or_(
                *(
                    col.icontains(f.q.strip(), autoescape=True)
                    for col in (
                        Contract.title,
                        Contract.parties,
                        Contract.counterparty,
                        Contract.notes,
                        Matter.title,
                        Matter.client_name,
                    )
                )
            )
        )
    if f.contract_type:
        stmt = stmt.where(Contract.contract_type == f.contract_type)
    if f.owner_id:
        stmt = stmt.where(Contract.owner_id == f.owner_id)
    if f.client and f.client.strip():
        stmt = stmt.where(Matter.client_name.icontains(f.client.strip(), autoescape=True))
    if f.department and f.department.strip():
        stmt = stmt.where(Contract.department.icontains(f.department.strip(), autoescape=True))
    if f.min_amount is not None:
        stmt = stmt.where(Contract.amount >= f.min_amount)
    if f.max_amount is not None:
        stmt = stmt.where(Contract.amount <= f.max_amount)
    out = await _contracts_out(
        db, roles, stmt.order_by(Contract.expiry_date.asc().nulls_last(), Contract.title), shares
    )
    return [c for c in out if _keep(c, f, p.user_id)]


async def _events_out(db: AsyncSession, c: Contract) -> list[EventOut]:
    rows = (
        await db.scalars(
            select(ContractEvent).where(ContractEvent.contract_id == c.id).order_by(ContractEvent.created_at)
        )
    ).all()
    names = await _names(db, {e.by_user for e in rows})
    return [
        EventOut(
            kind=cast(EventKind, e.kind),
            on_date=e.on_date,
            detail=e.detail or {},
            by=_person(e.by_user, names),
            created_at=e.created_at,
        )
        for e in rows
    ]


async def contract_detail(db: AsyncSession, p: Principal, contract_id: uuid.UUID) -> ContractDetail:
    c = await _contract(db, p, contract_id)
    role = await register_role(db, p, c.matter_id)
    roles = {c.matter_id: role} if role else {}
    shares = {} if role else await shares_for(db, p, {})
    [out] = await _contracts_out(db, roles, _contract_query().where(Contract.id == c.id), shares)
    rows = await _deadlines_out(db, roles, Deadline.contract_id == c.id, shared=set() if role else {c.id})
    if role in (None, REGISTER_ADMIN):  # read from outside the matter: on the record
        await audit.record(
            db, p, "contract.read_outside_matter", "contract", c.id, c.matter_id, {"as": out.access}
        )
    return ContractDetail(
        **out.model_dump(),
        deadlines=rows,
        shares=await _shares_out(db, roles, c),
        events=await _events_out(db, c),
    )


async def contract_document(db: AsyncSession, p: Principal, contract_id: uuid.UUID) -> tuple[bytes, str, str]:
    """The contract's document, for the matter team and for those it was shared with, document included
    (gap C17). Every opening from outside the matter is on the record."""
    detail = await contract_detail(db, p, contract_id)
    if detail.document_id is None or not detail.can_open_document:
        raise NotFound("There is no document you can open for this contract")
    doc = await db.get(Document, detail.document_id)
    version = (
        await db.get(DocumentVersion, doc.current_version_id) if doc and doc.current_version_id else None
    )
    if doc is None or version is None:
        raise NotFound("There is no document you can open for this contract")
    if detail.access != "edit" and detail.access != "read":
        await audit.record(
            db,
            p,
            "contract.document_outside_matter",
            "document",
            doc.id,
            doc.matter_id,
            {"contract": detail.id},
        )
    return get_storage().read(version.storage_key), version.mime, version.original_filename


async def summary_docx(db: AsyncSession, p: Principal, contract_id: uuid.UUID) -> tuple[bytes, str]:
    """A one-page terms summary in Word, and its file name."""
    detail = await contract_detail(db, p, contract_id)
    me = await db.get(User, p.user_id)
    await audit.record(
        db, p, "contract.summary_export", "contract", detail.id, detail.matter_id, {"format": "docx"}
    )
    safe = re.sub(r"[^\w\- ]+", "", detail.title).strip()[:80] or "contract"
    return build_summary(detail, me.name if me else p.email, today()), f"{safe} - terms summary.docx"


# --------------------------------------------------------------------------- sharing one contract


async def _shares_out(db: AsyncSession, roles: dict[uuid.UUID, str], c: Contract) -> list[ShareOut]:
    if c.matter_id not in roles:  # the person it was shared with does not see who else has it
        return []
    rows = (
        await db.execute(
            select(ContractShare, User.name, User.email)
            .join(User, User.id == ContractShare.user_id)
            .where(ContractShare.contract_id == c.id)
            .order_by(ContractShare.created_at)
        )
    ).all()
    names = await _names(db, {s.shared_by for s, _, _ in rows})
    now = today()
    return [
        ShareOut(
            user=Person(id=s.user_id, name=name),
            email=email,
            note=s.note,
            shared_by=Person(id=s.shared_by, name=names.get(s.shared_by, "Unknown user")),
            created_at=s.created_at,
            expires_on=s.expires_on,
            can_open_document=s.can_open_document,
            expired=s.expires_on is not None and s.expires_on < now,
        )
        for s, name, email in rows
    ]


async def _share_problem(db: AsyncSession, c: Contract, user: User | None) -> str | None:
    if user is None or not user.is_active:
        return "Choose active people in your firm"
    if user.role == "client":
        return "Contracts are not shared with client users. Use a guest link on the draft instead"
    walled = await db.scalar(
        select(EthicalWall.id).where(EthicalWall.user_id == user.id, EthicalWall.matter_id == c.matter_id)
    )
    if walled:
        return f"{user.name} is walled off this matter"
    if await user_matter_role(db, user.id, c.matter_id):
        return f"{user.name} is on the matter and already sees this contract"
    return None


async def share_contract(
    db: AsyncSession, p: Principal, contract_id: uuid.UUID, body: ShareIn
) -> ContractDetail:
    """Let colleagues off the matter read this contract and its deadlines, until a date if one is given, and
    open its document if allowed. Not the matter or its other documents. Sharing again with someone already
    on the list changes their note, end date and document access."""
    c = await _contract(db, p, contract_id, edit=True)
    if await matter_role(db, p, c.matter_id) not in MANAGER_ROLES:
        raise Forbidden("Only the matter lead or a partner on the matter can share a contract")
    if body.expires_on is not None and body.expires_on < today():
        raise Unprocessable("The end date of a share cannot be in the past")
    users = {u.id: u for u in (await db.scalars(select(User).where(User.id.in_(body.user_ids)))).all()}
    problems = [x for uid in body.user_ids if (x := await _share_problem(db, c, users.get(uid)))]
    if problems:
        raise Unprocessable("; ".join(dict.fromkeys(problems)))
    existing = {
        s.user_id: s
        for s in (
            await db.scalars(
                select(ContractShare).where(
                    ContractShare.contract_id == c.id, ContractShare.user_id.in_(body.user_ids)
                )
            )
        ).all()
    }
    note = (body.note or "").strip() or None
    added: list[uuid.UUID] = []
    for uid in body.user_ids:
        share = existing.get(uid)
        if share is None:
            db.add(
                ContractShare(
                    firm_id=p.firm_id,
                    contract_id=c.id,
                    matter_id=c.matter_id,
                    user_id=uid,
                    note=note,
                    shared_by=p.user_id,
                    expires_on=body.expires_on,
                    can_open_document=body.can_open_document,
                )
            )
            added.append(uid)
        else:
            share.note = note or share.note
            share.expires_on, share.can_open_document = body.expires_on, body.can_open_document
    await db.flush()
    await audit.record(
        db,
        p,
        "contract.share",
        "contract",
        c.id,
        c.matter_id,
        {
            "with": [str(u) for u in body.user_ids],
            "until": body.expires_on,
            "document": body.can_open_document,
        },
    )
    if added:
        await _tell_shared(db, p, c, added, note)
    return await contract_detail(db, p, c.id)


async def _tell_shared(
    db: AsyncSession, p: Principal, c: Contract, user_ids: list[uuid.UUID], note: str | None
) -> None:
    """Tell the people a contract was shared with, in the app and by e-mail (gap C5)."""
    me = await db.get(User, p.user_id)
    who = me.name if me else "A colleague"
    await notify(
        db,
        p.firm_id,
        user_ids,
        "contract.shared",
        f"{who} shared the contract “{c.title}” with you",
        note,
        f"/contracts/{c.id}",
    )


async def unshare_contract(
    db: AsyncSession, p: Principal, contract_id: uuid.UUID, user_id: uuid.UUID
) -> ContractDetail:
    c = await _contract(db, p, contract_id, edit=True)
    share = await db.scalar(
        select(ContractShare).where(ContractShare.contract_id == c.id, ContractShare.user_id == user_id)
    )
    if share is None:
        raise NotFound("It is not shared with that person")
    if await matter_role(db, p, c.matter_id) not in MANAGER_ROLES and share.shared_by != p.user_id:
        raise Forbidden(
            "Only the matter lead, a partner on the matter or the person who shared it can stop sharing"
        )
    await db.delete(share)
    await db.flush()
    await audit.record(db, p, "contract.unshare", "contract", c.id, c.matter_id, {"with": str(user_id)})
    return await contract_detail(db, p, c.id)


def _check(c: Contract) -> None:
    if (c.notice_count is None) != (c.notice_unit is None):
        raise Unprocessable("Give the notice period as a number and a unit (days or months)")
    if c.effective_date and c.expiry_date and c.expiry_date < c.effective_date:
        raise Unprocessable("The contract cannot end before it starts")
    if c.amount is not None:
        c.amount = Decimal(c.amount).quantize(Decimal("0.01"))
        c.currency = c.currency or "INR"


def _apply(c: Contract, fields: dict[str, Any]) -> list[str]:
    """Set what a person sent; mark read fields as theirs, so no later reading overwrites them."""
    evidence = dict(c.evidence or {})
    changed = []
    for name, value in fields.items():
        if isinstance(value, str):
            value = value.strip() or None
        if getattr(c, name) == value:
            continue
        setattr(c, name, value)
        changed.append(name)
        if name in READ_FIELDS:
            key = EVIDENCE_KEY.get(name, name)
            evidence[key] = {**(evidence.get(key) or {}), "edited": True, "conflict": None}
    c.evidence = evidence
    return changed


async def _check_owner(db: AsyncSession, owner_id: uuid.UUID | None) -> None:
    if owner_id is None:
        return
    user = await db.get(User, owner_id)
    if user is None or not user.is_active or user.role == "client":
        raise Unprocessable("A contract's owner must be an active person in the firm")


async def _check_draft(db: AsyncSession, matter_id: uuid.UUID, draft_id: uuid.UUID) -> Draft:
    draft = await db.get(Draft, draft_id)
    if draft is None or draft.matter_id != matter_id:
        raise NotFound("That draft is not in this matter")
    if await db.scalar(
        select(Contract.id).where(Contract.draft_id == draft_id, Contract.deleted_at.is_(None))
    ):
        raise Conflict("That draft is already on the contract register")
    return draft


async def create_contract(
    db: AsyncSession, p: Principal, matter_id: uuid.UUID, body: ContractCreate
) -> ContractDetail:
    await _edit_matter(db, p, matter_id)
    if body.document_id is not None:
        await _matter_document(db, matter_id, body.document_id)
        if await db.scalar(
            select(Contract.id).where(Contract.document_id == body.document_id, Contract.deleted_at.is_(None))
        ):
            raise Conflict("That document is already in the contract register")
    if body.draft_id is not None:
        await _check_draft(db, matter_id, body.draft_id)
    await _check_owner(db, body.owner_id)
    now = datetime.now(UTC)
    c = Contract(
        firm_id=p.firm_id,
        matter_id=matter_id,
        document_id=body.document_id,
        draft_id=body.draft_id,
        title=body.title.strip() or "Contract",
        stage="drafting" if body.draft_id is not None and body.stage == "signed" else body.stage,
        evidence={},
        confirmed_by=p.user_id,  # typed in by a person
        confirmed_at=now,
        created_by=p.user_id,
        updated_at=now,
    )
    _apply(c, body.model_dump(exclude={"title", "document_id", "draft_id", "stage"}, exclude_none=True))
    if c.owner_id is None:
        c.owner_id = p.user_id
    _check(c)
    db.add(c)
    await db.flush()
    await sync_contract_deadlines(db, c, p.user_id)
    await lifecycle.record(db, c, "registered", p.user_id, stage=c.stage)
    await audit.record(
        db, p, "contract.create", "contract", c.id, matter_id, {"title": c.title, "expiry": c.expiry_date}
    )
    return await contract_detail(db, p, c.id)


async def patch_contract(
    db: AsyncSession, p: Principal, contract_id: uuid.UUID, body: ContractPatch
) -> ContractDetail:
    c = await _contract(db, p, contract_id, edit=True)
    fields = body.model_dump(exclude_unset=True)
    if "title" in fields and not (fields["title"] or "").strip():
        raise Unprocessable("A contract needs a title")
    if fields.get("owner_id"):
        await _check_owner(db, fields["owner_id"])
    stage = fields.pop("stage", None)
    if stage is not None and stage != c.stage:
        if c.draft_id is not None and stage != "signed":
            raise Conflict("This contract follows its draft: its stage changes as the draft moves on")
    before = {k: getattr(c, k) for k in fields}
    was = (c.stage, c.terminated_on)
    changed = _apply(c, fields)
    if stage is not None and stage != c.stage:
        c.stage = stage
        changed.append("stage")
        if stage == "signed" and c.signed_on is None:
            c.signed_on = today()
    _check(c)
    if changed:
        c.updated_at = datetime.now(UTC)
        await db.flush()
        await sync_contract_deadlines(db, c, p.user_id)
        if "stage" in changed:
            kind = "signed" if c.stage == "signed" else "stage"
            await lifecycle.record(db, c, kind, p.user_id, c.signed_on if kind == "signed" else None,
                                   stage=c.stage, was=was[0])  # fmt: skip
        if c.terminated_on is not None and c.terminated_on != was[1]:
            await lifecycle.record(db, c, "terminated", p.user_id, c.terminated_on, was=was[1])
        dates = {
            k: [before[k], getattr(c, k)]
            for k in changed
            if k in ("effective_date", "expiry_date", "terminated_on", "notice_count", "notice_unit")
        }
        await audit.record(
            db, p, "contract.update", "contract", c.id, c.matter_id, {"fields": changed, "changes": dates}
        )
    return await contract_detail(db, p, contract_id)


async def _close_term(db: AsyncSession, p: Principal, c: Contract) -> None:
    """The person who renewed or ended a contract dealt with the open dates of the term that is over."""
    stamp = datetime.now(UTC)
    for d in (
        await db.scalars(
            select(Deadline).where(
                Deadline.contract_id == c.id, Deadline.source == "contract", Deadline.status == "open"
            )
        )
    ).all():
        d.status, d.closed_by, d.closed_at, d.updated_at = "done", p.user_id, stamp, stamp


async def renew_contract(
    db: AsyncSession, p: Principal, contract_id: uuid.UUID, body: RenewIn
) -> ContractDetail:
    """Record a renewal: a new end date. The old term's dates are closed by you and kept; new ones open."""
    c = await _contract(db, p, contract_id, edit=True)
    if c.stage != "signed":
        raise Conflict("Only a signed contract can be renewed")
    if c.terminated_on is not None:
        raise Conflict("A terminated contract cannot be renewed. Remove the termination first")
    old = c.expiry_date
    if old is not None and body.expiry_date <= old:
        raise Unprocessable("The new end date must be after the current one")
    await _close_term(db, p, c)
    _apply(c, {"expiry_date": body.expiry_date})
    _check(c)
    c.updated_at = datetime.now(UTC)
    await db.flush()
    await sync_contract_deadlines(db, c, p.user_id)
    note = (body.note or "").strip() or None
    await lifecycle.record(db, c, "renewed", p.user_id, None, was=old, until=body.expiry_date, note=note)
    await audit.record(
        db, p, "contract.renew", "contract", c.id, c.matter_id, {"from": old, "to": body.expiry_date}
    )
    return await contract_detail(db, p, contract_id)


async def end_contract(db: AsyncSession, p: Principal, contract_id: uuid.UUID, body: EndIn) -> ContractDetail:
    """Terminate, now or from a later day. Until then it stays live, and its end is a deadline (gap B3)."""
    c = await _contract(db, p, contract_id, edit=True)
    if c.stage != "signed":
        raise Conflict("Only a signed contract can be terminated. Delete a draft contract instead")
    if c.effective_date and body.terminated_on < c.effective_date:
        raise Unprocessable("A contract cannot end before it starts")
    was = c.terminated_on
    if body.terminated_on <= today():
        await _close_term(db, p, c)
    c.terminated_on, c.updated_at = body.terminated_on, datetime.now(UTC)
    await db.flush()
    await sync_contract_deadlines(db, c, p.user_id)
    note = (body.note or "").strip() or None
    await lifecycle.record(db, c, "terminated", p.user_id, body.terminated_on, was=was, note=note)
    await audit.record(
        db, p, "contract.terminate", "contract", c.id, c.matter_id, {"from": was, "to": body.terminated_on}
    )
    return await contract_detail(db, p, contract_id)


async def confirm_contract(db: AsyncSession, p: Principal, contract_id: uuid.UUID) -> ContractDetail:
    """A person has checked the terms against the document; its two own deadlines count as checked too."""
    c = await _contract(db, p, contract_id, edit=True)
    c.confirmed_by, c.confirmed_at = p.user_id, datetime.now(UTC)
    c.updated_at = c.confirmed_at
    await sync_contract_deadlines(db, c, p.user_id)
    await audit.record(
        db,
        p,
        "contract.confirm",
        "contract",
        c.id,
        c.matter_id,
        {"expiry": c.expiry_date, "notice_count": c.notice_count, "notice_unit": c.notice_unit},
    )
    return await contract_detail(db, p, contract_id)


async def delete_contract(db: AsyncSession, p: Principal, contract_id: uuid.UUID) -> None:
    """Takes it off the register and closes its own two deadlines. Other dates from the document stay."""
    c = await _contract(db, p, contract_id, edit=True)
    c.deleted_at = datetime.now(UTC)
    await db.flush()
    await sync_contract_deadlines(db, c, p.user_id)
    await audit.record(db, p, "contract.delete", "contract", c.id, c.matter_id, {"title": c.title})


# --------------------------------------------------------------------------- deadlines


async def list_deadlines(
    db: AsyncSession,
    p: Principal,
    *,
    matter_id: uuid.UUID | None = None,
    status: Status | Literal["all"] = "open",
    within_days: int | None = None,
    overdue: bool = False,
    to_check: bool = False,
    mine: bool = False,
    kind: Kind | None = None,
    assigned_to: uuid.UUID | None = None,
    due_from: date | None = None,
    due_to: date | None = None,
    contracts_only: bool = False,
    shared_only: bool = False,
) -> list[DeadlineOut]:
    """Earliest first. `within_days` keeps overdue ones: they have not stopped mattering."""
    roles = await _roles(db, p, matter_id)
    shared = await _shared(db, p, roles) if matter_id is None else set()
    if shared_only:
        roles = {}
    if not roles and not shared:
        return []
    where: list[Any] = []
    if kind is not None:
        where.append(Deadline.kind == kind)
    if assigned_to is not None:
        where.append(Deadline.assigned_to == assigned_to)
    if due_from is not None:
        where.append(Deadline.due_date >= due_from)
    if due_to is not None:
        where.append(Deadline.due_date <= due_to)
    if contracts_only:
        where.append(Deadline.contract_id.is_not(None))
    if status != "all":
        where.append(Deadline.status == status)
    if within_days is not None:
        where.append(Deadline.due_date <= today() + timedelta(days=within_days))
    if overdue:
        where.append(Deadline.due_date < today())
    if to_check:
        where.append(Deadline.confirmed_by.is_(None))
    if mine:
        where.append(Deadline.assigned_to == p.user_id)
    return await _deadlines_out(db, roles, *where, shared=shared)


async def summary(db: AsyncSession, p: Principal, matter_id: uuid.UUID | None) -> Summary:
    now = today()
    roles = await _roles(db, p, matter_id)
    shared = await _shared(db, p, roles) if matter_id is None else set()
    matters = list(roles)
    due = Deadline.due_date
    counts = (
        await db.execute(
            select(
                func.count().filter(due < now),
                func.count().filter(due.between(now, now + timedelta(days=7))),
                func.count().filter(due.between(now, now + timedelta(days=30))),
                func.count().filter(Deadline.confirmed_by.is_(None)),
                func.count().filter(Deadline.assigned_to == p.user_id),
            ).where(_deadline_scope(roles, shared), Deadline.status == "open")
        )
    ).one()
    contracts = (
        await db.scalars(
            select(Contract).where(
                or_(Contract.matter_id.in_(matters), Contract.id.in_(list(shared))),
                Contract.deleted_at.is_(None),
            )
        )
    ).all()
    stage = await lifecycle.stages(db, contracts)
    return Summary(
        today=now,
        overdue=counts[0],
        next_7=counts[1],
        next_30=counts[2],
        to_check=counts[3],
        mine=counts[4],
        contracts=len(contracts),
        contracts_expiring=sum(
            1 for c in contracts if _state(c, stage[c.id]) in ("expiring", "check_renewal")
        ),
        contracts_pending=sum(1 for c in contracts if stage[c.id] != "signed"),
    )


async def _check_assignee(db: AsyncSession, matter_id: uuid.UUID, user_id: uuid.UUID) -> None:
    if await user_matter_role(db, user_id, matter_id) is None:
        raise Unprocessable("A deadline can only be assigned to someone on the matter")


async def _one(db: AsyncSession, p: Principal, d: Deadline) -> DeadlineOut:
    [out] = await _deadlines_out(db, await _roles(db, p, d.matter_id), Deadline.id == d.id)
    return out


async def create_deadline(
    db: AsyncSession, p: Principal, matter_id: uuid.UUID, body: DeadlineCreate
) -> DeadlineOut:
    await _edit_matter(db, p, matter_id)
    if not body.title.strip():
        raise Unprocessable("A deadline needs a title")
    if body.assigned_to:
        await _check_assignee(db, matter_id, body.assigned_to)
    if body.document_id:
        await _matter_document(db, matter_id, body.document_id)
    if body.contract_id and (await _contract(db, p, body.contract_id)).matter_id != matter_id:
        raise NotFound("Contract not found")
    now = datetime.now(UTC)
    d = Deadline(
        firm_id=p.firm_id,
        matter_id=matter_id,
        contract_id=body.contract_id,
        document_id=body.document_id,
        kind=body.kind,
        title=body.title.strip(),
        due_date=body.due_date,
        remind_days=REMIND_DAYS[body.kind] if body.remind_days is None else body.remind_days,
        notes=(body.notes or "").strip() or None,
        source="person",
        status="open",
        assigned_to=body.assigned_to,
        confirmed_by=p.user_id,
        confirmed_at=now,
        created_by=p.user_id,
    )
    db.add(d)
    await db.flush()
    await audit.record(
        db, p, "deadline.create", "deadline", d.id, matter_id, {"title": d.title, "due_date": d.due_date}
    )
    return await _one(db, p, d)


async def patch_deadline(
    db: AsyncSession, p: Principal, deadline_id: uuid.UUID, body: DeadlinePatch
) -> DeadlineOut:
    d = await _deadline_for_edit(db, p, deadline_id)
    fields = body.model_dump(exclude_unset=True)
    if d.source == "contract" and {"title", "kind", "due_date", "confirmed"} & fields.keys():
        raise Conflict("This date comes from the contract's terms: change or confirm it on the contract")
    for name in ("title", "kind", "due_date", "remind_days", "status"):
        if name in fields and (fields[name] is None or not str(fields[name]).strip()):
            raise Unprocessable(f"{name} cannot be empty")
    if fields.get("assigned_to"):
        await _check_assignee(db, d.matter_id, fields["assigned_to"])
    now = datetime.now(UTC)
    confirmed = bool(fields.pop("confirmed", None))
    changes: dict[str, Any] = {}
    for name, value in fields.items():
        if isinstance(value, str):
            value = value.strip() or None
        old = getattr(d, name)
        if old != value:
            setattr(d, name, value)
            changes[name] = [old, value] if name in ("due_date", "status", "assigned_to", "kind") else True
    if "status" in changes:
        closed = d.status != "open"
        d.closed_by, d.closed_at = (p.user_id, now) if closed else (None, None)
    if "due_date" in changes:  # a person's date: the model's checks no longer describe it
        d.verified, d.flag = None, None
        confirmed = True
    if confirmed and d.confirmed_by is None:
        d.confirmed_by, d.confirmed_at = p.user_id, now
        changes["confirmed"] = True
    if changes:
        d.updated_at = now
        await db.flush()
        await audit.record(db, p, "deadline.update", "deadline", d.id, d.matter_id, changes)
    return await _one(db, p, d)


# --------------------------------------------------------------------------- reading documents


def _unread() -> Any:
    """Readable documents whose current version has not been read for dates (a failed reading is unread)."""
    return (
        select(Document.id)
        .outerjoin(
            DeadlineScan,
            (DeadlineScan.document_id == Document.id)
            & (DeadlineScan.version_id == Document.current_version_id)
            & (DeadlineScan.status != "failed"),
        )
        .where(
            Document.deleted_at.is_(None),
            Document.status.in_(READABLE),
            DeadlineScan.document_id.is_(None),
        )
    )


async def _last_job(db: AsyncSession, matter_id: uuid.UUID) -> Job | None:
    return await db.scalar(
        select(Job)
        .where(Job.matter_id == matter_id, Job.kind == JOB_KIND)
        .order_by(Job.created_at.desc())
        .limit(1)
    )


async def scan_status(db: AsyncSession, p: Principal, matter_id: uuid.UUID) -> ScanStatus:
    role = await require_matter_access(db, p, matter_id)
    unread = list((await db.scalars(_unread().where(Document.matter_id == matter_id))).all())
    rows = (
        await db.execute(
            select(DeadlineScan, Document.title)
            .join(Document, Document.id == DeadlineScan.document_id)
            .where(DeadlineScan.matter_id == matter_id, Document.deleted_at.is_(None))
            .order_by(DeadlineScan.scanned_at.desc())
        )
    ).all()
    job = await _last_job(db, matter_id)
    return ScanStatus(
        unread=len(unread),
        read=sum(1 for s, _ in rows if s.document_id not in set(unread)),
        job=ScanJob(
            id=job.id,
            status=job.status,
            done=job.done,
            total=job.total,
            progress=job.progress,
            current_step=job.current_step,
            error=job.error,
        )
        if job
        else None,
        problems=[
            ScanProblem(
                document_id=s.document_id,
                title=title,
                status=cast(Literal["empty", "failed", "done"], s.status),
                note=s.note,
            )
            for s, title in rows
            if s.note
        ],
        can_edit=role in EDIT_ROLES and not await matter_is_closed(db, matter_id),
    )


async def start_scan(db: AsyncSession, p: Principal, matter_id: uuid.UUID, body: ScanIn) -> ScanStatus:
    await _edit_matter(db, p, matter_id)
    last = await _last_job(db, matter_id)
    if last is not None and last.status in ACTIVE:
        raise Conflict("Documents in this matter are already being read for dates")
    if body.document_ids is None:
        docs = list(
            (
                await db.scalars(
                    _unread().where(Document.matter_id == matter_id).order_by(Document.created_at)
                )
            ).all()
        )
    else:
        docs = list(dict.fromkeys(body.document_ids))
        for document_id in docs:
            doc = await _matter_document(db, matter_id, document_id)
            if doc.status not in READABLE:
                raise Unprocessable(f"{doc.title} is not ready to read yet (status: {doc.status})")
    if not docs:
        raise Unprocessable("Every document in this matter has already been read for dates")
    job = Job(
        firm_id=p.firm_id,
        matter_id=matter_id,
        kind=JOB_KIND,
        status="queued",
        total=len(docs),
        done=0,
        created_by=p.user_id,
        current_step=f"Waiting to read {len(docs)} document(s)",
        payload={"document_ids": [str(d) for d in docs], "as_contracts": body.as_contracts, "failed": []},
    )
    db.add(job)
    await db.flush()
    await audit.record(
        db, p, "deadline.scan", "matter", matter_id, matter_id, {"job_id": job.id, "documents": len(docs)}
    )
    return await scan_status(db, p, matter_id)


async def bulk_scan(db: AsyncSession, p: Principal) -> BulkScanOut:
    """Read every unread document in every matter you can change, in one go (gap C10). Matters already being
    read are left alone."""
    roles = await register_roles(db, p)
    out = BulkScanOut(matters=0, documents=0, busy=0)
    for matter_id, role in roles.items():
        if role not in EDIT_ROLES:
            continue
        last = await _last_job(db, matter_id)
        if last is not None and last.status in ACTIVE:
            out.busy += 1
            continue
        docs = list(
            (
                await db.scalars(
                    _unread().where(Document.matter_id == matter_id).order_by(Document.created_at)
                )
            ).all()
        )
        if not docs:
            continue
        db.add(
            Job(
                firm_id=p.firm_id,
                matter_id=matter_id,
                kind=JOB_KIND,
                status="queued",
                total=len(docs),
                done=0,
                created_by=p.user_id,
                current_step=f"Waiting to read {len(docs)} document(s)",
                payload={"document_ids": [str(d) for d in docs], "as_contracts": None, "failed": []},
            )
        )
        out.matters += 1
        out.documents += len(docs)
    await db.flush()
    await audit.record(
        db,
        p,
        "deadline.scan_all",
        "firm",
        p.firm_id,
        None,
        {"matters": out.matters, "documents": out.documents},
    )
    return out


# --------------------------------------------------------------------------- exports


def _day(d: date | None) -> str:
    return f"{d:%d %b %Y}" if d else ""


async def export_calendar(db: AsyncSession, p: Principal, matter_id: uuid.UUID | None, mine: bool) -> bytes:
    rows = await list_deadlines(db, p, matter_id=matter_id, mine=mine)
    await audit.record(
        db,
        p,
        "deadline.export",
        "matter" if matter_id else "firm",
        matter_id,
        matter_id,
        {"format": "ics", "deadlines": len(rows)},
    )
    return build_ics(rows)


async def export_register(db: AsyncSession, p: Principal, matter_id: uuid.UUID | None) -> bytes:
    contracts = await list_contracts(db, p, matter_id, None, None)
    deadlines = await list_deadlines(db, p, matter_id=matter_id, status="all")
    sheet1 = [
        [
            "Contract",
            "Matter",
            "Client",
            "Type",
            "Stage",
            "Owner",
            "Department",
            "Counterparty",
            "Parties",
            "Status",
            "Starts",
            "Ends",
            "Renewal",
            "Notice",
            "Give notice by",
            "Value",
            "Amount",
            "Currency",
            "Checked by",
            "To check",
            "Notes",
        ]
    ]
    for c in contracts:
        doubts = [f"{k.replace('_', ' ')}: {e.conflict or e.flag}" for k, e in c.evidence.items()
                  if e.conflict or (e.flag and not e.edited)]  # fmt: skip
        sheet1.append(
            [
                c.title,
                c.matter_title,
                c.client,
                (c.contract_type or "").upper() if c.contract_type == "nda" else (c.contract_type or ""),
                c.stage.replace("_", " "),
                c.owner.name if c.owner else "",
                c.department or "",
                c.counterparty or "",
                c.parties or "",
                c.state.replace("_", " "),
                _day(c.effective_date),
                _day(c.ends_on),
                RENEWAL_LABEL.get(c.renewal or "", ""),
                f"{c.notice_count} {c.notice_unit}" if c.notice_count else "",
                _day(c.notice_deadline),
                c.value or "",
                f"{c.amount:.2f}" if c.amount is not None else "",
                c.currency or "",
                c.confirmed_by.name if c.confirmed_by else "NOT CHECKED",
                "; ".join(doubts),
                c.notes or "",
            ]
        )
    sheet2 = [
        [
            "Due",
            "Deadline",
            "Kind",
            "Matter",
            "Status",
            "Assigned to",
            "Checked by",
            "Document",
            "Page",
            "Quote",
        ]
    ]
    for d in deadlines:
        sheet2.append(
            [
                _day(d.due_date),
                d.title,
                d.kind.replace("_", " "),
                d.matter_title,
                "overdue" if d.urgency == "overdue" else d.status,
                d.assigned_to.name if d.assigned_to else "",
                d.confirmed_by.name if d.confirmed_by else "NOT CHECKED",
                d.document_title or "",
                str(d.page_from or ""),
                d.quote or "",
            ]
        )
    await audit.record(
        db,
        p,
        "contract.export",
        "matter" if matter_id else "firm",
        matter_id,
        matter_id,
        {"format": "xlsx", "contracts": len(contracts), "deadlines": len(deadlines)},
    )
    return build_xlsx(
        [
            (
                "Contracts",
                sheet1,
                [34, 30, 24, 12, 16, 18, 16, 28, 36, 14, 13, 13, 14, 12, 14, 24, 14, 9, 18, 40, 40],
            ),
            ("Deadlines", sheet2, [13, 44, 14, 30, 12, 18, 18, 30, 7, 60]),
        ]
    )
