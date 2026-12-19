"""Drafting studio service: generate and revise general documents (streamed), history, hand edits with saved
versions, sharing, soft delete and Word export. Every model call is audited like the Assistant's ("ai.call").

Who may do what (gap C1). Firm roles give no access of their own: admins and partners see a document only
through its matter or its owner, like any other matter content (SRS 2, design 3.1).

| Action                                   | document in a matter             | document without a matter        |
|------------------------------------------|----------------------------------|----------------------------------|
| read, export, check against a playbook   | matter members (walls apply)     | owner; people it is shared with  |
| edit text and title, revise              | lead, partner, member on matter  | owner; people shared with "edit" |
| delete, move, share                      | its owner (if an editor); lead or partner on the matter | owner     |

The owner is the author of the first version. Anyone else gets 404, as if the document did not exist (ADR-007).

Hand edits (gap B12): every save keeps the earlier text as a saved version that can be read and restored. A save
names the version it started from; if someone saved in between, the answer is 409 with who saved and when.
"""

import asyncio
import hashlib
import json
import logging
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import and_, delete, false, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit
from app.core.errors import Conflict, Forbidden, NotFound, Unavailable, Unprocessable
from app.core.llm import Done, LLMError, Message, ModelNotAllowed, Notice, TextDelta, gateway_for
from app.core.models import Firm, User
from app.core.permissions import EDIT_ROLES, MANAGER_ROLES, accessible_matter_ids, matter_role, matter_roles
from app.core.security import Principal
from app.db.session import tenant_session
from app.modules.matters.models import Matter
from app.modules.studio import prompts
from app.modules.studio.docx import build_studio_docx
from app.modules.studio.models import StudioDocument, StudioSave, StudioShare
from app.modules.studio.schemas import (
    DocumentDetail,
    DocumentOut,
    DocumentUpdate,
    GenerateRequest,
    Person,
    RestoreRequest,
    ReviseRequest,
    RevisionOut,
    SaveDetail,
    SaveOut,
    ShareIn,
    ShareOut,
)
from app.modules.studio.templates import BY_KEY, TEMPLATES, Template

log = logging.getLogger("dataviv.studio")


class StudioSettings(BaseSettings):
    """DATAVIV_STUDIO_* in backend/.env. Kept here so the add-on needs no change to core settings."""

    model_config = SettingsConfigDict(
        env_prefix="DATAVIV_STUDIO_", env_file=Path(__file__).resolve().parents[3] / ".env", extra="ignore"
    )
    # A full contract runs to 3,000-5,000 tokens; reasoning models also spend some of this on thinking.
    max_output_tokens: int = 6000


settings = StudioSettings()
LOOP_WARNING = (
    "Stopped early: the model started repeating itself. The repeated part was removed; check the end of "
    "the document, and give more facts or instructions if it is too thin."
)
IST = timezone(timedelta(hours=5, minutes=30))


def templates() -> list[dict[str, Any]]:
    return [t.as_dict() for t in TEMPLATES]


def _staff(p: Principal) -> None:
    if p.role == "client":
        raise Forbidden("Client users cannot use the drafting studio")


def _template(key: str) -> Template:
    return BY_KEY.get(key) or BY_KEY["custom"]


# --------------------------------------------------------------------------- access (gap C1)


@dataclass(frozen=True)
class Access:
    edit: bool  # change the text or title, revise
    manage: bool  # delete, move, share


def _matter_access(doc: StudioDocument, p: Principal, role: str) -> Access:
    editor = role in EDIT_ROLES
    return Access(edit=editor, manage=role in MANAGER_ROLES or (editor and doc.owner_id == p.user_id))


async def _access(db: AsyncSession, p: Principal, doc: StudioDocument) -> Access | None:
    """What the principal may do with the document; None = may not see it."""
    if p.role == "client":
        return None
    if doc.matter_id is not None:
        role = await matter_role(db, p, doc.matter_id)
        return None if role is None else _matter_access(doc, p, role)
    if doc.owner_id == p.user_id:
        return Access(edit=True, manage=True)
    share = await db.scalar(
        select(StudioShare.access).where(
            StudioShare.family_id == doc.family_id, StudioShare.user_id == p.user_id
        )
    )
    return None if share is None else Access(edit=share == "edit", manage=False)


async def _doc(
    db: AsyncSession, p: Principal, doc_id: uuid.UUID, *, lock: bool = False
) -> tuple[StudioDocument, Access]:
    _staff(p)
    stmt = select(StudioDocument).where(StudioDocument.id == doc_id, StudioDocument.deleted_at.is_(None))
    if lock:
        stmt = stmt.with_for_update()
    doc = await db.scalar(stmt)
    if doc is None:
        raise NotFound("Document not found")
    access = await _access(db, p, doc)
    if access is None:
        if doc.matter_id is not None:  # a wall or no membership: on record like any matter denial
            await audit.record_isolated(p, "studio.access_denied", "studio_document", doc.id, doc.matter_id)
        raise NotFound("Document not found")
    return doc, access


async def visible_document(db: AsyncSession, p: Principal, doc_id: uuid.UUID) -> StudioDocument:
    """The document if the principal may read it, else NotFound. For other modules (clause checks)."""
    doc, _ = await _doc(db, p, doc_id)
    return doc


def _need_edit(access: Access) -> None:
    if not access.edit:
        raise Forbidden("You can read this document but not change it")


def _need_manage(access: Access, what: str) -> None:
    if not access.manage:
        raise Forbidden(f"Only the document's owner, or a lead or partner on its matter, can {what}")


async def _matter_for_new(db: AsyncSession, p: Principal, matter_id: uuid.UUID) -> None:
    """The principal may file a document under this matter (an editor on it), else 404/403."""
    role = await matter_role(db, p, matter_id)
    if role is None:
        await audit.record_isolated(p, "matter.access_denied", "matter", matter_id, matter_id)
        raise NotFound("Matter not found")
    if role not in EDIT_ROLES:
        raise Forbidden("Viewers on this matter cannot add documents to it")


def _visible_filter(allowed: set[uuid.UUID], p: Principal) -> Any:
    """SQL condition: the studio documents the principal may see."""
    family = func.coalesce(StudioDocument.root_id, StudioDocument.id)
    shared = select(StudioShare.family_id).where(StudioShare.user_id == p.user_id)
    in_matter = StudioDocument.matter_id.in_(allowed) if allowed else false()
    return or_(
        in_matter,
        and_(
            StudioDocument.matter_id.is_(None),
            or_(StudioDocument.owner_id == p.user_id, family.in_(shared)),
        ),
    )


# --------------------------------------------------------------------------- output


async def _people(db: AsyncSession, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, Person]:
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return {}
    rows = (await db.execute(select(User.id, User.name).where(User.id.in_(wanted)))).all()
    return {i: Person(id=i, name=n) for i, n in rows}


def _person(people: dict[uuid.UUID, Person], uid: uuid.UUID) -> Person:
    return people.get(uid) or Person(id=uid, name="Unknown")


async def _matter_titles(db: AsyncSession, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return {}
    return {
        r[0]: r[1] for r in (await db.execute(select(Matter.id, Matter.title).where(Matter.id.in_(wanted))))
    }


def _out(
    doc: StudioDocument,
    people: dict[uuid.UUID, Person],
    access: Access,
    *,
    versions: int = 1,
    matters: dict[uuid.UUID, str] | None = None,
    shared: bool = False,
) -> DocumentOut:
    t = _template(doc.template)
    return DocumentOut(
        id=doc.id,
        family_id=doc.family_id,
        parent_id=doc.parent_id,
        template=doc.template,
        template_name=t.name,
        category=t.category,
        title=doc.title,
        summary=prompts.describe(doc.inputs, t),
        status=doc.status,
        error=doc.error,
        model=doc.model,
        created_by=_person(people, doc.created_by),
        created_at=doc.created_at,
        updated_at=doc.updated_at,
        versions=versions,
        matter_id=doc.matter_id,
        matter_title=(matters or {}).get(doc.matter_id) if doc.matter_id else None,
        owner=_person(people, doc.owner_id),
        shared=shared,
        edit_version=doc.edit_version,
        edited_by=_person(people, doc.edited_by) if doc.edited_by else None,
        edited_at=doc.edited_at,
        can_edit=access.edit,
        can_manage=access.manage,
    )


# --------------------------------------------------------------------------- history


async def list_documents(
    db: AsyncSession,
    p: Principal,
    q: str | None,
    template: str | None,
    mine: bool,
    limit: int,
    matter_id: uuid.UUID | None = None,
) -> list[DocumentOut]:
    """The documents the principal may see, newest first, one row per document (its latest version)."""
    _staff(p)
    allowed = await accessible_matter_ids(db, p)
    family = func.coalesce(StudioDocument.root_id, StudioDocument.id)
    live = and_(StudioDocument.deleted_at.is_(None), _visible_filter(allowed, p))
    ranked = select(
        StudioDocument.id.label("id"),
        family.label("family"),
        func.row_number().over(partition_by=family, order_by=StudioDocument.created_at.desc()).label("rn"),
        func.count().over(partition_by=family).label("n"),
    ).where(live)
    if template:
        ranked = ranked.where(StudioDocument.template == template)
    if mine:
        ranked = ranked.where(StudioDocument.owner_id == p.user_id)
    if matter_id is not None:
        ranked = ranked.where(StudioDocument.matter_id == matter_id)
    sub = ranked.subquery()
    stmt = (
        select(StudioDocument, sub.c.n)
        .join(sub, sub.c.id == StudioDocument.id)
        .where(sub.c.rn == 1)
        .order_by(StudioDocument.updated_at.desc())
        .limit(limit)
    )
    if q and q.strip():
        words = text(
            "tsv @@ (websearch_to_tsquery('english', :q) || websearch_to_tsquery('simple', :q))"
        ).bindparams(q=q.strip())
        hits = (
            await db.scalars(
                select(family)
                .where(live, or_(StudioDocument.title.ilike(f"%{q.strip()}%"), words))
                .limit(1000)
            )
        ).all()
        stmt = stmt.where(sub.c.family.in_(set(hits) or {uuid.UUID(int=0)}))
    rows = (await db.execute(stmt)).all()
    docs = [d for d, _ in rows]
    people = await _people(db, {x for d in docs for x in (d.created_by, d.owner_id, d.edited_by)})
    matters = await _matter_titles(db, {d.matter_id for d in docs})
    roles = await matter_roles(db, p) if any(d.matter_id for d in docs) else {}
    families = {d.family_id for d in docs}
    share_rows = (
        (
            await db.execute(
                select(StudioShare.family_id, StudioShare.user_id, StudioShare.access).where(
                    StudioShare.family_id.in_(families)
                )
            )
        ).all()
        if families
        else []
    )
    shared_with_me = {f: a for f, u, a in share_rows if u == p.user_id}
    shared_any = {f for f, _, _ in share_rows}
    out = []
    for d, n in rows:
        if d.matter_id is not None:
            access = _matter_access(d, p, roles.get(d.matter_id, "viewer"))
        elif d.owner_id == p.user_id:
            access = Access(edit=True, manage=True)
        else:
            access = Access(edit=shared_with_me.get(d.family_id) == "edit", manage=False)
        out.append(
            _out(d, people, access, versions=int(n), matters=matters, shared=d.family_id in shared_any)
        )
    return out


async def _family(db: AsyncSession, family_id: uuid.UUID) -> list[StudioDocument]:
    return list(
        (
            await db.scalars(
                select(StudioDocument)
                .where(
                    or_(StudioDocument.id == family_id, StudioDocument.root_id == family_id),
                    StudioDocument.deleted_at.is_(None),
                )
                .order_by(StudioDocument.created_at)
            )
        ).all()
    )


async def _detail(db: AsyncSession, p: Principal, doc: StudioDocument, access: Access) -> DocumentDetail:
    family = await _family(db, doc.family_id)
    ids: set[uuid.UUID | None] = {d.created_by for d in family}
    people = await _people(db, ids | {doc.created_by, doc.owner_id, doc.edited_by})
    matters = await _matter_titles(db, {doc.matter_id})
    shared = bool(
        await db.scalar(select(StudioShare.id).where(StudioShare.family_id == doc.family_id).limit(1))
    )
    base = _out(doc, people, access, versions=len(family), matters=matters, shared=shared)
    return DocumentDetail(
        **base.model_dump(),
        inputs={k: str(v) for k, v in doc.inputs.items()},
        instructions=doc.instructions,
        content=doc.content,
        input_tokens=doc.input_tokens,
        output_tokens=doc.output_tokens,
        latency_ms=doc.latency_ms,
        cost_usd=doc.cost_usd,
        revisions=[
            RevisionOut(
                id=d.id,
                parent_id=d.parent_id,
                instructions=d.instructions,
                status=d.status,
                created_by=_person(people, d.created_by),
                created_at=d.created_at,
            )
            for d in family
        ],
    )


async def detail(db: AsyncSession, p: Principal, doc_id: uuid.UUID) -> DocumentDetail:
    doc, access = await _doc(db, p, doc_id)
    return await _detail(db, p, doc, access)


# --------------------------------------------------------------------------- hand edits (gap B12)


class EditConflict(Conflict):
    """Someone saved the text after the version the caller started from."""

    title = "Edit conflict"

    def __init__(self, detail: str, current: dict[str, Any]) -> None:
        super().__init__(detail)
        self.current = current


def _ist(t: datetime | None) -> str:
    return t.astimezone(IST).strftime("%d %b %Y at %H:%M") if t else "just now"


async def _first_save(db: AsyncSession, doc: StudioDocument) -> None:
    """Keep the text as written before the first hand edit replaces it (version 1)."""
    if await db.scalar(select(StudioSave.id).where(StudioSave.document_id == doc.id).limit(1)):
        return
    db.add(
        StudioSave(
            firm_id=doc.firm_id,
            document_id=doc.id,
            version_no=doc.edit_version,
            title=doc.title,
            content=doc.content,
            note="As written" if doc.parent_id is None else "As revised",
            saved_by=doc.created_by,
            saved_at=doc.updated_at,
        )
    )
    await db.flush()


async def _check_base(db: AsyncSession, doc: StudioDocument, base_version: int | None, force: bool) -> None:
    if base_version is None or force or base_version == doc.edit_version:
        return
    if base_version > doc.edit_version:
        raise Unprocessable(f"Version {base_version} of this text does not exist")
    who = (await _people(db, {doc.edited_by or doc.created_by})).get(doc.edited_by or doc.created_by)
    name = who.name if who else "Someone"
    raise EditConflict(
        f"{name} saved a newer version of this text on {_ist(doc.edited_at)} while you were editing. "
        "Your changes are not saved yet: keep yours, take theirs, or look at theirs first. Every version is kept.",
        {
            "edit_version": doc.edit_version,
            "edited_by": {"id": str(who.id), "name": who.name} if who else None,
            "edited_at": doc.edited_at.isoformat() if doc.edited_at else None,
            "your_version": base_version,
        },
    )


async def _save_text(
    db: AsyncSession, p: Principal, doc: StudioDocument, title: str, content: str, note: str
) -> int:
    """Record a new saved version and make it the document's text. Returns its number."""
    await _first_save(db, doc)
    number = doc.edit_version + 1
    db.add(
        StudioSave(
            firm_id=doc.firm_id,
            document_id=doc.id,
            version_no=number,
            title=title,
            content=content,
            note=note,
            saved_by=p.user_id,
        )
    )
    doc.title, doc.content = title, content
    doc.edit_version, doc.edited_by, doc.edited_at = number, p.user_id, func.clock_timestamp()
    doc.updated_at = func.clock_timestamp()
    if doc.status == "failed" and content.strip():
        doc.status, doc.error = "complete", None  # the lawyer finished it by hand
    return number


async def _move(
    db: AsyncSession, p: Principal, doc: StudioDocument, access: Access, target: uuid.UUID | None
) -> None:
    """File the whole document (every version) under a matter, or take it out (owner only)."""
    if target == doc.matter_id:
        return
    _need_manage(access, "move it")
    if target is None and doc.owner_id != p.user_id:
        raise Forbidden("Only the document's owner can take it out of its matter")
    if target is not None:
        await _matter_for_new(db, p, target)
    family = doc.family_id
    await db.execute(
        update(StudioDocument)
        .where(or_(StudioDocument.id == family, StudioDocument.root_id == family))
        .values(matter_id=target)
    )
    if target is not None:  # the matter's membership decides from now on
        await db.execute(delete(StudioShare).where(StudioShare.family_id == family))
    await audit.record(
        db,
        p,
        "studio.move",
        "studio_document",
        family,
        target or doc.matter_id,
        {"from": str(doc.matter_id) if doc.matter_id else None, "to": str(target) if target else None},
    )
    doc.matter_id = target


async def update_document(
    db: AsyncSession, p: Principal, doc_id: uuid.UUID, body: DocumentUpdate
) -> DocumentDetail:
    doc, access = await _doc(db, p, doc_id, lock=True)  # row lock: two saves never take one number
    new_text = body.content is not None and body.content != doc.content
    if body.title is not None or new_text:
        _need_edit(access)
        if doc.status == "streaming":
            raise Conflict("The document is still being written")
    if new_text:  # before anything changes: a conflict leaves everything as it was
        await _check_base(db, doc, body.base_version, body.force)
    if "matter_id" in body.model_fields_set and body.matter_id != doc.matter_id:
        await _move(db, p, doc, access, body.matter_id)
        await db.flush()
        access = await _access(db, p, doc) or Access(edit=False, manage=False)
    changed: dict[str, Any] = {}
    title = body.title.strip() if body.title is not None else doc.title
    if title != doc.title:
        changed["title"] = title
    if body.content is not None and new_text:
        number = await _save_text(db, p, doc, title, body.content, "Edited")
        changed.update(content_chars=len(body.content), version=number, base=body.base_version)
        if body.force and body.base_version is not None and body.base_version < number - 1:
            changed["saved_on_top"] = True
    if title != doc.title:  # a rename alone is not a new version of the text
        doc.title = title
        doc.updated_at = func.clock_timestamp()
    if changed:
        await audit.record(db, p, "studio.update", "studio_document", doc.id, doc.matter_id, changed)
        await db.flush()
        await db.refresh(doc)
    return await _detail(db, p, doc, access)


async def list_saves(db: AsyncSession, p: Principal, doc_id: uuid.UUID) -> list[SaveOut]:
    """Every saved state of this version's text, newest first."""
    doc, _ = await _doc(db, p, doc_id)
    saves = (
        await db.scalars(
            select(StudioSave).where(StudioSave.document_id == doc.id).order_by(StudioSave.version_no.desc())
        )
    ).all()
    if not saves:  # never edited by hand: the text as written is the only version
        people = await _people(db, {doc.created_by})
        return [
            SaveOut(
                version_no=doc.edit_version,
                title=doc.title,
                chars=len(doc.content),
                note="As written" if doc.parent_id is None else "As revised",
                saved_by=_person(people, doc.created_by),
                saved_at=doc.updated_at,
                current=True,
            )
        ]
    people = await _people(db, {s.saved_by for s in saves})
    return [
        SaveOut(
            version_no=s.version_no,
            title=s.title,
            chars=len(s.content),
            note=s.note,
            saved_by=_person(people, s.saved_by),
            saved_at=s.saved_at,
            current=s.version_no == doc.edit_version,
        )
        for s in saves
    ]


async def get_save(db: AsyncSession, p: Principal, doc_id: uuid.UUID, version_no: int) -> SaveDetail:
    doc, _ = await _doc(db, p, doc_id)
    save = await db.scalar(
        select(StudioSave).where(StudioSave.document_id == doc.id, StudioSave.version_no == version_no)
    )
    if save is None:
        if version_no != doc.edit_version:
            raise NotFound("Saved version not found")
        people = await _people(db, {doc.edited_by or doc.created_by})
        return SaveDetail(
            version_no=doc.edit_version,
            title=doc.title,
            chars=len(doc.content),
            note="As written" if doc.parent_id is None else "As revised",
            saved_by=_person(people, doc.edited_by or doc.created_by),
            saved_at=doc.edited_at or doc.updated_at,
            current=True,
            content=doc.content,
        )
    people = await _people(db, {save.saved_by})
    return SaveDetail(
        version_no=save.version_no,
        title=save.title,
        chars=len(save.content),
        note=save.note,
        saved_by=_person(people, save.saved_by),
        saved_at=save.saved_at,
        current=save.version_no == doc.edit_version,
        content=save.content,
    )


async def restore_save(
    db: AsyncSession, p: Principal, doc_id: uuid.UUID, version_no: int, body: RestoreRequest
) -> DocumentDetail:
    """Make an earlier saved version the current text, as a new version (nothing is lost)."""
    doc, access = await _doc(db, p, doc_id, lock=True)
    _need_edit(access)
    if doc.status == "streaming":
        raise Conflict("The document is still being written")
    save = await db.scalar(
        select(StudioSave).where(StudioSave.document_id == doc.id, StudioSave.version_no == version_no)
    )
    if save is None:
        raise NotFound("Saved version not found")
    if version_no == doc.edit_version:
        raise Unprocessable("This is already the current text")
    await _check_base(db, doc, body.base_version, body.force)
    number = await _save_text(db, p, doc, save.title, save.content, f"Restored version {version_no}")
    await audit.record(
        db,
        p,
        "studio.restore",
        "studio_document",
        doc.id,
        doc.matter_id,
        {"restored": version_no, "version": number, "base": body.base_version},
    )
    await db.flush()
    await db.refresh(doc)
    return await _detail(db, p, doc, access)


# --------------------------------------------------------------------------- sharing (gap C1)


async def list_shares(db: AsyncSession, p: Principal, doc_id: uuid.UUID) -> list[ShareOut]:
    doc, _ = await _doc(db, p, doc_id)
    rows = (
        await db.scalars(
            select(StudioShare).where(StudioShare.family_id == doc.family_id).order_by(StudioShare.created_at)
        )
    ).all()
    people = await _people(db, {s.user_id for s in rows})
    return [ShareOut(user=_person(people, s.user_id), access=s.access, created_at=s.created_at) for s in rows]


async def share(
    db: AsyncSession, p: Principal, doc_id: uuid.UUID, user_id: uuid.UUID, body: ShareIn
) -> list[ShareOut]:
    """The owner shares a document without a matter (every version) with a colleague."""
    doc, access = await _doc(db, p, doc_id)
    if doc.matter_id is not None:
        raise Unprocessable("This document belongs to a matter: add the person to the matter instead")
    _need_manage(access, "share it")
    if user_id == doc.owner_id:
        raise Unprocessable("The owner already has the document")
    user = await db.get(User, user_id)  # RLS: only people in the same firm
    if user is None or not user.is_active:
        raise NotFound("User not found")
    if user.role == "client":
        raise Unprocessable("Client users cannot use the drafting studio")
    existing = await db.scalar(
        select(StudioShare).where(StudioShare.family_id == doc.family_id, StudioShare.user_id == user_id)
    )
    if existing is None:
        db.add(
            StudioShare(
                firm_id=p.firm_id,
                family_id=doc.family_id,
                user_id=user_id,
                access=body.access,
                created_by=p.user_id,
            )
        )
    else:
        existing.access = body.access
    await audit.record(
        db,
        p,
        "studio.share",
        "studio_document",
        doc.family_id,
        None,
        {"user_id": str(user_id), "access": body.access},
    )
    await db.flush()
    return await list_shares(db, p, doc_id)


async def unshare(db: AsyncSession, p: Principal, doc_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """The owner removes someone; anyone may remove themselves."""
    doc, access = await _doc(db, p, doc_id)
    if user_id != p.user_id:
        _need_manage(access, "change who it is shared with")
    result = await db.execute(
        delete(StudioShare).where(StudioShare.family_id == doc.family_id, StudioShare.user_id == user_id)
    )
    if result.rowcount:  # type: ignore[attr-defined]
        await audit.record(
            db, p, "studio.unshare", "studio_document", doc.family_id, None, {"user_id": str(user_id)}
        )


async def delete_document(db: AsyncSession, p: Principal, doc_id: uuid.UUID) -> None:
    """Soft-deletes the document with all its versions."""
    doc, access = await _doc(db, p, doc_id)
    _need_manage(access, "delete it")
    fam = doc.family_id
    result = await db.execute(
        update(StudioDocument)
        .where(
            or_(StudioDocument.id == fam, StudioDocument.root_id == fam), StudioDocument.deleted_at.is_(None)
        )
        .values(deleted_at=func.now())
    )
    await audit.record(
        db,
        p,
        "studio.delete",
        "studio_document",
        fam,
        doc.matter_id,
        {"versions": result.rowcount},  # type: ignore[attr-defined]
    )


# --------------------------------------------------------------------------- generate / revise


@dataclass
class Prepared:
    principal: Principal
    doc_id: uuid.UUID
    family_id: uuid.UUID
    parent_id: uuid.UUID | None
    template: str
    title: str
    model: str
    policy: dict[str, Any]
    messages: list[Message]


async def _model(db: AsyncSession, p: Principal, requested: str | None) -> tuple[dict[str, Any], str]:
    firm = await db.get(Firm, p.firm_id)
    policy = firm.model_policy if firm else {}
    try:
        return policy, gateway_for(policy).policy.resolve("draft", requested)
    except ModelNotAllowed as e:
        raise Unprocessable(str(e)) from e
    except LLMError as e:
        raise Unavailable(str(e)) from e


async def prepare_generate(db: AsyncSession, p: Principal, body: GenerateRequest) -> Prepared:
    _staff(p)
    t = BY_KEY.get(body.template)
    if t is None:
        raise Unprocessable(f"Unknown template {body.template!r}. Choose one from GET /v1/studio/templates")
    keys = {f.key for f in t.fields}
    unknown = sorted(set(body.inputs) - keys)
    if unknown:
        raise Unprocessable(f"Unknown field(s) for {t.name}: {', '.join(unknown)}")
    inputs = {k: v.strip() for k, v in body.inputs.items() if v.strip()}
    missing = [f.label for f in t.fields if f.required and f.key not in inputs]
    if missing and not body.instructions.strip():
        raise Unprocessable(f"Fill in {', '.join(missing)}, or describe the document in the instructions")
    if body.matter_id is not None:
        await _matter_for_new(db, p, body.matter_id)
    policy, model = await _model(db, p, body.model)
    title = (body.title or "").strip()
    if not title:
        lead = prompts.describe(inputs, t)
        title = f"{t.name}: {lead}" if lead else t.name
    doc = StudioDocument(
        firm_id=p.firm_id,
        template=t.key,
        title=title[:300],
        inputs=inputs,
        instructions=body.instructions.strip(),
        status="streaming",
        model=model,
        created_by=p.user_id,
        owner_id=p.user_id,
        matter_id=body.matter_id,
    )
    db.add(doc)
    await db.flush()
    await audit.record(
        db,
        p,
        "studio.generate",
        "studio_document",
        doc.id,
        body.matter_id,
        {"template": t.key, "fields": sorted(inputs), "instruction_chars": len(doc.instructions)},
    )
    return Prepared(
        p, doc.id, doc.id, None, t.key, doc.title, model, policy,
        prompts.build_messages(t, inputs, doc.instructions),
    )  # fmt: skip


async def prepare_revise(db: AsyncSession, p: Principal, doc_id: uuid.UUID, body: ReviseRequest) -> Prepared:
    parent, access = await _doc(db, p, doc_id)
    _need_edit(access)
    if parent.status != "complete" or not parent.content.strip():
        raise Conflict("Only a finished document can be revised")
    t = _template(parent.template)
    root = parent if parent.root_id is None else await db.get(StudioDocument, parent.root_id)
    policy, model = await _model(db, p, body.model)
    inputs = {k: str(v) for k, v in parent.inputs.items()}
    doc = StudioDocument(
        firm_id=p.firm_id,
        root_id=parent.family_id,
        parent_id=parent.id,
        template=parent.template,
        title=parent.title,
        inputs=inputs,
        instructions=body.instructions.strip(),
        status="streaming",
        model=model,
        created_by=p.user_id,
        owner_id=parent.owner_id,  # the family keeps its owner and its matter
        matter_id=parent.matter_id,
    )
    db.add(doc)
    await db.flush()
    await audit.record(
        db,
        p,
        "studio.revise",
        "studio_document",
        doc.id,
        parent.matter_id,
        {"parent_id": str(parent.id), "instruction_chars": len(doc.instructions)},
    )
    messages = prompts.revise_messages(
        t, inputs, root.instructions if root else "", parent.content, body.instructions
    )
    return Prepared(
        p, doc.id, parent.family_id, parent.id, parent.template, doc.title, model, policy, messages
    )


def sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str, ensure_ascii=False)}\n\n"


def _prompt_hash(messages: list[Message]) -> str:
    h = hashlib.sha256()
    for m in messages:
        h.update(m.role.encode() + b"\x00" + m.content.encode() + b"\x00")
    return h.hexdigest()


async def _finish(
    prep: Prepared, values: dict[str, Any], audit_detail: dict[str, Any] | None
) -> DocumentDetail:
    async with tenant_session(prep.principal.firm_id) as db:
        doc = await db.get(StudioDocument, prep.doc_id)
        assert doc is not None
        for k, v in values.items():
            setattr(doc, k, v)
        doc.updated_at = func.clock_timestamp()
        if audit_detail is not None:
            await audit.record(
                db, prep.principal, "ai.call", "studio_document", doc.id, doc.matter_id, audit_detail
            )
        await db.flush()
        await db.refresh(doc)
        access = await _access(db, prep.principal, doc) or Access(edit=False, manage=False)
        return await _detail(db, prep.principal, doc, access)


async def run(prep: Prepared) -> AsyncIterator[str]:
    """SSE stream: meta → (notice | delta)* → done, or error. Always leaves the row final."""
    finished = False
    yield sse(
        "meta",
        {
            "document_id": prep.doc_id,
            "family_id": prep.family_id,
            "parent_id": prep.parent_id,
            "template": prep.template,
            "title": prep.title,
            "model": prep.model,
        },
    )
    try:
        buf: list[str] = []
        done: Done | None = None
        guard = prompts.LoopGuard()
        items = gateway_for(prep.policy).stream(
            "draft", prep.messages, model=prep.model, max_tokens=settings.max_output_tokens
        )
        try:
            async for item in items:
                if isinstance(item, TextDelta):
                    buf.append(item.text)
                    yield sse("delta", {"text": item.text})
                    if guard.feed(item.text):  # stop the model instead of paying for the loop
                        yield sse("notice", {"text": LOOP_WARNING})
                        break
                elif isinstance(item, Notice):
                    yield sse("notice", {"text": item.text})
                elif isinstance(item, Done):
                    done = item
        except LLMError as e:
            out = await _finish(
                prep,
                {"content": prompts.clean("".join(buf)), "status": "failed", "error": str(e)},
                {"task": "draft", "model": prep.model, "error": str(e), "status": e.status},
            )
            finished = True
            yield sse(
                "error",
                {
                    "detail": str(e),
                    "status": e.status,
                    "retry_after": e.retry_after,
                    "document": out.model_dump(mode="json"),
                },
            )
            return
        finally:
            close = getattr(items, "aclose", None)  # an async generator: closing it ends the model request
            if close is not None:
                await close()

        content = prompts.clean("".join(buf))
        usage = done.usage if done else None
        warning = None  # stored in `error` on a complete document: shown, but the text is usable
        if guard.looping:
            content, warning = prompts.trim_loop(content, guard.looping), LOOP_WARNING
        elif usage and usage.output_tokens >= settings.max_output_tokens:
            warning = (
                f"The model reached the length limit ({settings.max_output_tokens:,} tokens), so the end may "
                "be missing. Ask for the rest with a revision, or raise DATAVIV_STUDIO_MAX_OUTPUT_TOKENS."
            )
        values: dict[str, Any] = {
            "content": content,
            "status": "complete" if content else "failed",
            "error": warning if content else "The model returned no text. Try again, or shorten the request.",
            "model": done.model if done else prep.model,
            "input_tokens": usage.input_tokens if usage else None,
            "output_tokens": usage.output_tokens if usage else None,
            "latency_ms": done.latency_ms if done else None,
            "cost_usd": round(done.cost_usd, 6) if done else None,
        }
        out = await _finish(
            prep,
            values,
            {
                "task": "draft",
                "feature": "studio",
                "template": prep.template,
                "model": values["model"],
                "prompt_sha256": _prompt_hash(prep.messages),
                "input_tokens": values["input_tokens"],
                "output_tokens": values["output_tokens"],
                "latency_ms": values["latency_ms"],
                "cost_usd": values["cost_usd"],
            },
        )
        finished = True
        yield sse("done", out.model_dump(mode="json"))
    finally:
        if not finished:  # client went away or something unexpected: never leave a "streaming" row
            try:
                await asyncio.shield(
                    _finish(prep, {"status": "failed", "error": "Writing was interrupted."}, None)
                )
            except Exception:  # best effort while unwinding: never mask the original problem
                log.exception("Could not mark studio document %s as interrupted", prep.doc_id)


# --------------------------------------------------------------------------- export


async def export_docx(db: AsyncSession, p: Principal, doc_id: uuid.UUID) -> tuple[bytes, str]:
    doc, _ = await _doc(db, p, doc_id)
    if doc.status == "streaming" or not doc.content.strip():
        raise Conflict("The document has no finished text to export yet")
    body, notes = prompts.split_notes(doc.content)
    footer = (
        f"Prepared with Dataviv AI OS on {doc.updated_at:%d %b %Y}. "
        "A draft for review by an advocate: check every fact, placeholder and statutory reference before use."
    )
    data = build_studio_docx(body, notes, footer)
    await audit.record(db, p, "studio.export", "studio_document", doc.id, doc.matter_id, {"format": "docx"})
    safe = "".join(c if c.isalnum() or c in " -_" else "_" for c in doc.title)[:60].strip() or "document"
    return data, f"{safe}.docx"
