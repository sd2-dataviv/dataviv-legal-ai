"""A contract from first draft to signature, and what happened to it after (gaps A2, A3, A4).

Before it is signed, a contract followed through a matter draft takes its stage from that draft: drafting, in
review, approved, out for signature. When the envelope comes back completed, the contract is marked signed, its
signed copy becomes its document, and the worker reads that copy for dates (autoread.py) without anyone asking.

Each closure (signed, renewed, terminated) is an event with the person who did it: the team dashboard counts
those, not deadline ticks.
"""

import re
import uuid
from collections.abc import Iterable
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.contracts.dates import IST, today
from app.modules.contracts.models import Contract, ContractEvent
from app.modules.contracts.sync import sync_contract_deadlines
from app.modules.drafts.models import Draft
from app.modules.esign.models import SignatureRequest

STAGES = ("drafting", "in_review", "approved", "out_for_signature", "signed")
TYPES = (
    "nda",
    "services",
    "employment",
    "lease",
    "supply",
    "licence",
    "purchase",
    "loan",
    "partnership",
    "other",
)

# A first guess at the type from the title (gap A5); a person can change it. First match wins.
_TYPE_WORDS = (
    ("non-disclosure", "nda"),
    ("non disclosure", "nda"),
    ("nda", "nda"),
    ("confidentiality", "nda"),
    ("leave and licen", "lease"),
    ("lease", "lease"),
    ("tenancy", "lease"),
    ("rent", "lease"),
    ("employment", "employment"),
    ("appointment", "employment"),
    ("licen", "licence"),
    ("supply", "supply"),
    ("purchase", "purchase"),
    ("sale", "purchase"),
    ("loan", "loan"),
    ("facility", "loan"),
    ("partnership", "partnership"),
    ("joint venture", "partnership"),
    ("service", "services"),
    ("maintenance", "services"),
    ("consult", "services"),
    ("courier", "services"),
    ("transport", "services"),
    ("logistics", "services"),
    ("retainer", "services"),
)
_WORD = re.compile(r"[a-z0-9]+")
_COMPANY = {
    "llp",
    "ltd",
    "limited",
    "pvt",
    "private",
    "co",
    "company",
    "inc",
    "the",
    "and",
    "of",
    "m",
    "s",
    "llc",
}


def guess_type(*titles: str | None) -> str | None:
    text = " ".join(t for t in titles if t).lower()
    for words, kind in _TYPE_WORDS:
        if re.search(rf"\b{re.escape(words)}", text):
            return kind
    return None


def guess_counterparty(parties: str | None, client: str | None) -> str | None:
    """The party that is not the firm's client, from "A and B" as read from the document."""
    if not parties:
        return None
    names = [x.strip(" .,;:()") for x in re.split(r"\s+and\s+|;|\n", parties) if x.strip(" .,;:()")]
    if len(names) < 2:
        return None
    ours = set(_WORD.findall((client or "").lower())) - _COMPANY
    others = [n for n in names if not (ours & (set(_WORD.findall(n.lower())) - _COMPANY))]
    return others[0][:300] if len(others) == 1 else None


OUT = ("sent", "delivered")


def _from_draft(draft_status: str | None, signature: str | None, fallback: str) -> str:
    if signature == "completed":
        return "signed"
    if signature in OUT:
        return "out_for_signature"
    if draft_status == "approved":
        return "approved"
    if draft_status == "in_review":
        return "in_review"
    if draft_status in ("draft", "changes_requested"):
        return "drafting"
    return fallback  # the draft is gone: keep what was last recorded


async def stages(db: AsyncSession, contracts: Iterable[Contract]) -> dict[uuid.UUID, str]:
    """Each contract's stage. A signed one stays signed; an unsigned one with a draft follows the draft."""
    contracts = list(contracts)
    out = {c.id: c.stage for c in contracts}
    linked = {c.draft_id: c for c in contracts if c.draft_id is not None and c.stage != "signed"}
    if not linked:
        return out
    drafts: dict[uuid.UUID, str] = {
        r[0]: r[1]
        for r in (await db.execute(select(Draft.id, Draft.status).where(Draft.id.in_(list(linked)))))
    }
    latest: dict[uuid.UUID, str] = {}
    for draft_id, status in (
        await db.execute(
            select(SignatureRequest.draft_id, SignatureRequest.status)
            .where(SignatureRequest.draft_id.in_(list(linked)))
            .order_by(SignatureRequest.sent_at)
        )
    ).all():
        if status not in ("voided", "declined"):
            latest[draft_id] = status
        else:
            latest.pop(draft_id, None)
    for draft_id, c in linked.items():
        out[c.id] = _from_draft(drafts.get(draft_id), latest.get(draft_id), c.stage)
    return out


async def record(
    db: AsyncSession,
    c: Contract,
    kind: str,
    by: uuid.UUID | None,
    on: date | None = None,
    **detail: Any,
) -> None:
    db.add(
        ContractEvent(
            firm_id=c.firm_id,
            matter_id=c.matter_id,
            contract_id=c.id,
            kind=kind,
            on_date=on or today(),
            detail={k: (str(v) if isinstance(v, date | uuid.UUID) else v) for k, v in detail.items()},
            by_user=by,
        )
    )
    await db.flush()


async def track_draft(db: AsyncSession, draft: Draft, user_id: uuid.UUID) -> Contract | None:
    """A contract draft joins the register as soon as it exists, so contracts in progress are counted."""
    if draft.kind != "contract":
        return None
    known = await db.scalar(
        select(Contract).where(Contract.draft_id == draft.id, Contract.deleted_at.is_(None))
    )
    if known is not None:
        return known
    now = datetime.now(UTC)
    named = (draft.contract_type or "").strip().lower()
    c = Contract(
        firm_id=draft.firm_id,
        matter_id=draft.matter_id,
        draft_id=draft.id,
        title=draft.title[:300] or "Contract",
        contract_type=named if named in TYPES else guess_type(draft.contract_type, draft.title),
        amount=draft.contract_value,
        currency="INR" if draft.contract_value is not None else None,
        stage="drafting",
        evidence={},
        owner_id=user_id,
        created_by=user_id,
        updated_at=now,
    )
    db.add(c)
    await db.flush()
    await record(db, c, "registered", user_id, stage="drafting", draft_id=draft.id)
    return c


async def on_signed(db: AsyncSession, req: SignatureRequest, draft: Draft) -> Contract | None:
    """An envelope came back completed: the contract is signed and its signed copy is its document (gap A2).
    A draft of any other kind (a notice, a letter) is not a contract and is left alone."""
    c = await db.scalar(select(Contract).where(Contract.draft_id == draft.id, Contract.deleted_at.is_(None)))
    if c is None:
        c = await track_draft(db, draft, req.sent_by)
        if c is None:
            return None
    if c.stage == "signed" and c.document_id == req.signed_document_id:
        return c  # already done (a second check of the same envelope)
    signed_on = (req.completed_at or datetime.now(UTC)).astimezone(IST).date()
    c.stage, c.signed_on = "signed", c.signed_on or signed_on
    if req.signed_document_id is not None and c.document_id is None:
        c.document_id = req.signed_document_id
    c.updated_at = datetime.now(UTC)
    await db.flush()
    await record(
        db,
        c,
        "signed",
        req.sent_by,
        signed_on,
        request_id=req.id,
        version_no=req.version_no,
        document_id=req.signed_document_id,
    )
    await sync_contract_deadlines(db, c, req.sent_by)
    return c
