"""Talking to contracts (CTR-09; gaps C9, C14, C26).

"Which leases end before June?", "Who must we notify this month?", "Which contracts have no liability cap?",
"What does the Brightloom agreement say about termination?"

The model sees two things for the contracts the caller can open:
- the register's rows: each one's state, days left and last day to give notice are worked out by the app, so the
  model reads dates instead of counting them;
- passages from the contracts' own documents that bear on the question, for the people who may open them. For a
  question across the register the best passages of each document are read; for one contract, its document is
  read whole when it fits, or its opening and the passages that bear on the question when it is long.

Every contract it mentions is cited [S1]; a date in the answer that no cited contract holds is flagged. Each
question and answer is kept in a thread, so the next question can build on it ("and which of those renew?").

The database connection is given back while the model thinks (gap C26): reading the register, calling the model
and saving the answer are three separate short steps.
"""

import re
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import bindparam, delete, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit
from app.core.errors import NotFound, TooManyRequests, Unavailable
from app.core.llm import LLMError, Message, gateway_for
from app.core.models import Firm
from app.core.security import Principal
from app.db.session import tenant_session
from app.modules.assistant.retrieval import query_terms
from app.modules.contracts import service
from app.modules.contracts.dates import find_dates, today
from app.modules.contracts.models import ContractQuestion
from app.modules.contracts.schemas import (
    AskIn,
    AskOut,
    AskQuote,
    AskSource,
    AskThread,
    AskTurn,
    ClauseItem,
    ContractOut,
    ContractText,
)
from app.modules.vault.models import Chunk

MAX_CONTRACTS = 120
DOC_CONTRACTS = 12  # in a register-wide question, how many contracts' passages are read
PASSAGES_EACH = 2
PASSAGE_CHARS = 900
ONE_CONTRACT_CHARS = 14_000  # one contract's document is read whole up to this size
ONE_CONTRACT_PASSAGES = 10
HISTORY_TURNS = 4

STATE_LABEL = {
    "pending": "Not signed yet",
    "active": "Active",
    "expiring": "Ending soon",
    "expired": "Expired",
    "check_renewal": "Past its end date and renews automatically: check whether it was renewed",
    "terminated": "Terminated",
    "no_end_date": "No end date",
}
STAGE_LABEL = {
    "drafting": "being drafted",
    "in_review": "in review",
    "approved": "approved, not sent for signature",
    "out_for_signature": "out for signature",
    "signed": "signed",
}
RENEWAL_LABEL = {"auto": "Automatic", "option": "By agreement", "none": "No renewal"}
_CITE = re.compile(r"\[([^\]]*S\d+[^\]]*)\]")
_REF = re.compile(r"S\d+")
_PAREN_CITE = re.compile(r"\((\s*S\d+(?:\s*[,;]\s*S\d+)*\s*)\)")
_WORD = re.compile(r"[a-z0-9]{3,}")
_SPACES = re.compile(r"[\u00a0\u2007\u2009\u202f]")

SYSTEM = (
    "You answer questions about a law firm's contracts. Use only the contract records and document passages "
    "given. The app has already worked out each contract's state, the days left and the last day to give notice: "
    "use those fields and never count days or months yourself. Cite every contract you mention with its id in "
    "square brackets, like [S2]. When a passage of a contract's document is the basis of what you say, cite that "
    "contract and quote the words that matter. When a contract's document was searched and nothing was found on "
    "the question, say so for that contract rather than guessing what it says. If the records and passages do "
    "not answer the question, say so plainly. Be brief; when you name several contracts, use a short list. "
    "Write dates as 31 Dec 2026."
)

_PASSAGES_SQL = text(
    """
    WITH q AS (SELECT to_tsquery('english', :terms) || to_tsquery('simple', :terms) AS tsq),
    ranked AS (
        SELECT c.id, c.document_id, c.page_from, c.page_to, c.text, c.ordinal,
               ts_rank_cd(c.tsv, q.tsq, 32) AS rank,
               row_number() OVER (PARTITION BY c.document_id
                                  ORDER BY ts_rank_cd(c.tsv, q.tsq, 32) DESC, c.ordinal) AS n
          FROM chunks c CROSS JOIN q
         WHERE c.document_id = ANY(:docs) AND c.tsv @@ q.tsq
    )
    SELECT id, document_id, page_from, page_to, text, rank, ordinal FROM ranked WHERE n <= :each
     ORDER BY rank DESC, ordinal
    """
).bindparams(bindparam("docs", type_=ARRAY(PGUUID(as_uuid=True))))


@dataclass
class Found:
    chunk_id: uuid.UUID
    page_from: int
    page_to: int
    text: str
    rank: float
    ordinal: int


def _day(d: date | None) -> str:
    return f"{d.day} {d:%b %Y}" if d else "not stated"


def _money(c: ContractOut) -> str:
    if c.amount is not None:
        return f"{c.currency or 'INR'} {c.amount:,.2f}" + (f" ({c.value})" if c.value else "")
    return c.value or "not stated"


def record(ref: str, c: ContractOut, found: list[Found] | None = None, searched: bool = False) -> str:
    ends = _day(c.ends_on)
    if c.ends_on and c.days_left is not None:
        ends += f" ({'in ' + str(c.days_left) + ' days' if c.days_left >= 0 else str(-c.days_left) + ' days ago'})"
    notice = "not stated"
    if c.notice_count and c.notice_unit:
        notice = f"{c.notice_count} {c.notice_unit}; last day to give notice: {_day(c.notice_deadline)}"
    lines = [
        f"Contract: {c.title}",
        f"Matter: {c.matter_title} (client: {c.client})",
        f"Type: {c.contract_type or 'not stated'}",
        f"Stage: {STAGE_LABEL.get(c.stage, c.stage)}",
        f"Counterparty: {c.counterparty or 'not stated'}",
        f"Parties: {(c.parties or 'not stated')[:300]}",
        f"Owner in the firm: {c.owner.name if c.owner else 'not stated'}",
        f"Value: {_money(c)}",
        f"Starts: {_day(c.effective_date)}",
        f"Ends: {ends}",
        f"State: {STATE_LABEL[c.state]}",
        f"Term: {c.term or 'not stated'}",
        f"Renewal: {RENEWAL_LABEL.get(c.renewal or '', 'not stated')}",
        f"Notice period: {notice}",
    ]
    if c.terminated_on:
        lines.append(f"Terminated on: {_day(c.terminated_on)}")
    lines.append(f"Terms checked by a person: {'yes' if c.confirmed_by else 'no'}")
    if c.notes:
        lines.append(f"Notes: {' '.join(c.notes.split())[:300]}")
    if found:
        for f in found:
            pages = str(f.page_from) if f.page_from == f.page_to else f"{f.page_from}-{f.page_to}"
            lines.append(f'<passage page="{pages}">\n{f.text.strip()}\n</passage>')
    elif searched:
        lines.append("Its document was searched for this question: no passage about it was found.")
    return f'<source id="{ref}">\n' + "\n".join(lines) + "\n</source>"


def pick(contracts: list[ContractOut], question: str) -> list[ContractOut]:
    """All of them when they fit; otherwise the ones sharing words with the question, then the soonest to end."""
    if len(contracts) <= MAX_CONTRACTS:
        return contracts
    words = set(_WORD.findall(question.lower()))

    def score(c: ContractOut) -> int:
        text_ = " ".join(
            filter(None, (c.title, c.matter_title, c.parties, c.counterparty, c.notes, c.term, c.value))
        ).lower()
        return len(words & set(_WORD.findall(text_)))

    ranked = sorted(enumerate(contracts), key=lambda ic: (-score(ic[1]), ic[0]))  # list is soonest-first
    return [c for _, c in ranked[:MAX_CONTRACTS]]


def brackets(answer: str) -> str:
    """Models sometimes cite "(S3)" or "(S1, S2)" despite being asked for [S3]: write those as [..] so they
    count as citations and link to their contracts. Other words in parentheses are left alone."""
    return _PAREN_CITE.sub(lambda m: f"[{m[1].strip()}]", answer)


def cited(answer: str) -> list[str]:
    out: list[str] = []
    for group in _CITE.findall(answer):
        for ref in _REF.findall(group):
            if ref not in out:
                out.append(ref)
    return out


def odd_dates(answer: str, sources: list[ContractOut], quotes: list[str] | None = None) -> list[date]:
    """Dates the answer gives that none of its cited contracts (or the passages read) holds: the model may
    have counted."""
    known: set[date] = {today()}
    for c in sources:
        known |= {
            d
            for d in (
                c.effective_date,
                c.expiry_date,
                c.notice_deadline,
                c.terminated_on,
                c.ends_on,
                c.signed_on,
            )
            if d
        }
    for q in quotes or []:
        known |= set(find_dates(_SPACES.sub(" ", q)))
    flat = _SPACES.sub(" ", answer)  # models write "31\u202fDec\u202f2026"
    return sorted({d for d in find_dates(flat) if d not in known})


def _readable(c: ContractOut) -> bool:
    """Its document may be read for this person: on the matter, or shared with them document included."""
    return c.document_id is not None and (c.access in ("edit", "read") or c.can_open_document)


async def _passages(
    db: AsyncSession, question: str, contracts: list[ContractOut], each: int
) -> dict[uuid.UUID, list[Found]]:
    docs = [c.document_id for c in contracts if _readable(c) and c.document_id]
    terms = query_terms(question)
    if not docs or not terms:
        return {}
    out: dict[uuid.UUID, list[Found]] = defaultdict(list)
    rows = await db.execute(_PASSAGES_SQL, {"terms": " | ".join(terms), "docs": docs, "each": each})
    for cid, doc, p1, p2, body, rank, ordinal in rows.all():
        out[doc].append(Found(cid, int(p1), int(p2), str(body)[:PASSAGE_CHARS], float(rank), int(ordinal)))
    return out


async def _whole(db: AsyncSession, question: str, c: ContractOut) -> list[Found]:
    """One contract: the whole document if it fits, else its opening and the passages that bear on the question."""
    if not _readable(c) or c.document_id is None:
        return []
    rows = (
        await db.execute(
            select(Chunk.id, Chunk.page_from, Chunk.page_to, Chunk.text, Chunk.ordinal)
            .where(Chunk.document_id == c.document_id)
            .order_by(Chunk.ordinal)
        )
    ).all()
    if not rows:
        return []
    every = [Found(r[0], int(r[1]), int(r[2]), str(r[3]), 0.0, int(r[4])) for r in rows]
    if sum(len(f.text) for f in every) <= ONE_CONTRACT_CHARS:
        return every
    best = (await _passages(db, question, [c], ONE_CONTRACT_PASSAGES)).get(c.document_id, [])
    chosen = {every[0].chunk_id: every[0]} | {f.chunk_id: f for f in best}
    out: list[Found] = []
    used = 0
    for f in sorted(chosen.values(), key=lambda f: f.ordinal):
        if out and used + len(f.text) > ONE_CONTRACT_CHARS:
            break
        used += len(f.text)
        out.append(f)
    return out


async def _thread(db: AsyncSession, p: Principal, thread_id: uuid.UUID) -> list[ContractQuestion]:
    rows = list(
        (
            await db.scalars(
                select(ContractQuestion)
                .where(ContractQuestion.thread_id == thread_id, ContractQuestion.user_id == p.user_id)
                .order_by(ContractQuestion.created_at)
            )
        ).all()
    )
    if not rows:
        raise NotFound("Conversation not found")
    return rows


@dataclass
class _Gathered:
    everything: list[ContractOut]
    chosen: list[ContractOut]
    found: dict[uuid.UUID, list[Found]]
    searched: set[uuid.UUID]
    history: list[ContractQuestion]
    policy: dict[str, Any]
    note: str | None


async def _gather(db: AsyncSession, p: Principal, body: AskIn) -> _Gathered:
    history = await _thread(db, p, body.thread_id) if body.thread_id else []
    if body.contract_id is not None:
        detail = await service.contract_detail(db, p, body.contract_id)
        everything = [ContractOut(**detail.model_dump(exclude={"deadlines", "shares", "events"}))]
    else:
        everything = await service.list_contracts(db, p, body.matter_id)
    chosen = pick(everything, body.question)
    found: dict[uuid.UUID, list[Found]] = {}
    searched: set[uuid.UUID] = set()
    notes: list[str] = []
    if body.read_documents and chosen:
        if body.contract_id is not None:
            c = chosen[0]
            if _readable(c) and c.document_id:
                found[c.id] = await _whole(db, body.question, c)
                searched.add(c.id)
        else:
            by_doc = await _passages(db, body.question, chosen, PASSAGES_EACH)
            readable = [c for c in chosen if _readable(c)]
            searched = {c.id for c in readable}
            hits = sorted(
                (c for c in readable if c.document_id in by_doc),
                key=lambda c: -max(f.rank for f in by_doc[c.document_id or uuid.UUID(int=0)]),
            )
            for c in hits[:DOC_CONTRACTS]:
                found[c.id] = by_doc[c.document_id or uuid.UUID(int=0)]
            if len(hits) > DOC_CONTRACTS:
                notes.append(
                    f"{len(hits)} contracts' documents mention this; passages of the {DOC_CONTRACTS} closest were "
                    "read. Ask about one contract to read it in full"
                )
                searched -= {c.id for c in hits[DOC_CONTRACTS:]}
    if len(chosen) < len(everything):
        notes.insert(
            0,
            f"The register has {len(everything)} contracts; the {len(chosen)} closest to your question were read",
        )
    firm = await db.get(Firm, p.firm_id)
    return _Gathered(
        everything=everything,
        chosen=chosen,
        found=found,
        searched=searched,
        history=history,
        policy=dict(firm.model_policy or {}) if firm else {},
        note=". ".join(notes) + "." if notes else None,
    )


def _messages(body: AskIn, g: _Gathered, refs: dict[str, ContractOut]) -> list[Message]:
    states = Counter(STATE_LABEL[c.state].split(":")[0] for c in g.everything)
    totals = ", ".join(f"{k}: {v}" for k, v in states.items())
    context = (
        f"Today is {_day(today())}.\nRegister totals: {len(g.everything)} contracts ({totals}).\n"
        + (f"{g.note}\n" if g.note else "")
        + "\n"
        + "\n\n".join(record(r, c, g.found.get(c.id), c.id in g.searched) for r, c in refs.items())
    )
    messages = [Message("system", SYSTEM)]
    for turn in g.history[-HISTORY_TURNS:]:
        messages += [Message("user", turn.question), Message("assistant", turn.answer)]
    messages.append(Message("user", f"{context}\n\nQuestion: {body.question.strip()}"))
    return messages


async def ask(p: Principal, body: AskIn) -> AskOut:
    # 1. Read what the caller may see, then give the connection back
    async with tenant_session(p.firm_id) as db:
        g = await _gather(db, p, body)
    thread_id = body.thread_id or uuid.uuid4()
    refs = {f"S{i + 1}": c for i, c in enumerate(g.chosen)}
    if not g.chosen:
        return AskOut(
            answer="There are no contracts on the register for the matters you can open.",
            sources=[],
            considered=0,
            total=0,
            model=None,
            note=None,
            odd_dates=[],
            thread_id=thread_id,
        )

    # 2. The model, with no database connection held
    try:
        completion = await gateway_for(g.policy).complete("qa", _messages(body, g, refs), max_tokens=2000)
    except LLMError as e:
        if e.status == 429:
            raise TooManyRequests(str(e)) from e
        raise Unavailable(str(e)) from e
    answer = brackets(completion.text.strip()) or "The model gave no answer. Try again."
    used = [r for r in cited(answer) if r in refs]
    sources = [
        AskSource(
            ref=r,
            contract_id=refs[r].id,
            title=refs[r].title,
            matter_id=refs[r].matter_id,
            matter_title=refs[r].matter_title,
            state=refs[r].state,
            expiry_date=refs[r].expiry_date,
            notice_deadline=refs[r].notice_deadline,
            quotes=[
                AskQuote(
                    text=f.text[:400],
                    page=f.page_from,
                    chunk_id=f.chunk_id if refs[r].access in ("edit", "read") else None,
                )
                for f in g.found.get(refs[r].id, [])[:3]
            ],
        )
        for r in used
    ]
    quotes = [f.text for c in (refs[r] for r in used) for f in g.found.get(c.id, [])]
    out = AskOut(
        answer=answer,
        sources=sources,
        considered=len(g.chosen),
        total=len(g.everything),
        model=completion.model,
        note=g.note,
        odd_dates=odd_dates(answer, [refs[r] for r in used], quotes),
        thread_id=thread_id,
        documents_read=len(g.found),
    )

    # 3. Keep the turn and put the question on the record
    async with tenant_session(p.firm_id) as db:
        db.add(
            ContractQuestion(
                firm_id=p.firm_id,
                user_id=p.user_id,
                thread_id=thread_id,
                matter_id=body.matter_id,
                contract_id=body.contract_id,
                question=body.question.strip(),
                answer=answer,
                sources=[s.model_dump(mode="json") for s in sources],
            )
        )
        await audit.record(
            db,
            p,
            "contracts.ask",
            "contract" if body.contract_id else "contract_register",
            body.contract_id,
            body.matter_id,
            {
                "considered": len(g.chosen),
                "cited": len(used),
                "documents_read": len(g.found),
                "thread": thread_id,
                "model": completion.model,
            },
        )
    return out


# --------------------------------------------------------------------------- conversations


async def threads(db: AsyncSession, p: Principal, contract_id: uuid.UUID | None) -> list[AskThread]:
    """Your conversations, newest first (about one contract, or all)."""
    stmt = select(ContractQuestion).where(ContractQuestion.user_id == p.user_id)
    if contract_id is not None:
        stmt = stmt.where(ContractQuestion.contract_id == contract_id)
    rows = (await db.scalars(stmt.order_by(ContractQuestion.created_at))).all()
    first: dict[uuid.UUID, ContractQuestion] = {}
    count: Counter[uuid.UUID] = Counter()
    last: dict[uuid.UUID, Any] = {}
    for r in rows:
        first.setdefault(r.thread_id, r)
        count[r.thread_id] += 1
        last[r.thread_id] = r.created_at
    out = [
        AskThread(
            thread_id=t,
            matter_id=q.matter_id,
            contract_id=q.contract_id,
            started_at=q.created_at,
            first_question=q.question,
            turns=count[t],
        )
        for t, q in first.items()
    ]
    out.sort(key=lambda t: last[t.thread_id], reverse=True)
    return out[:50]


async def thread(db: AsyncSession, p: Principal, thread_id: uuid.UUID) -> list[AskTurn]:
    return [
        AskTurn(
            id=r.id,
            question=r.question,
            answer=r.answer,
            sources=[AskSource.model_validate(s) for s in r.sources or []],
            created_at=r.created_at,
        )
        for r in await _thread(db, p, thread_id)
    ]


async def forget(db: AsyncSession, p: Principal, thread_id: uuid.UUID) -> None:
    await _thread(db, p, thread_id)
    await db.execute(
        delete(ContractQuestion).where(
            ContractQuestion.thread_id == thread_id, ContractQuestion.user_id == p.user_id
        )
    )


# --------------------------------------------------------------------------- a contract's text and clauses

MAX_TEXT = 200_000


async def contract_text(db: AsyncSession, p: Principal, contract_id: uuid.UUID) -> ContractText:
    """Its document's text, to check against a playbook (gap C8), for those who may open the document."""
    c = await service.contract_detail(db, p, contract_id)
    if c.document_id is None or not _readable(c):
        raise NotFound("There is no document you can open for this contract")
    rows = (
        await db.scalars(select(Chunk.text).where(Chunk.document_id == c.document_id).order_by(Chunk.ordinal))
    ).all()
    text_ = "\n\n".join(rows)
    return ContractText(text=text_[:MAX_TEXT], truncated=len(text_) > MAX_TEXT)


_NUMBER = re.compile(r"^\s*((?:clause|section|article)\s+)?(\d+(?:\.\d+)*|[ivxlc]+)[.)]?\s+(.+)$", re.I)


async def clauses(db: AsyncSession, p: Principal, contract_id: uuid.UUID) -> list[ClauseItem]:
    """The headings of the contract's document, in order: a list of its clauses (gap C9)."""
    c = await service.contract_detail(db, p, contract_id)
    if c.document_id is None or not _readable(c):
        return []
    rows = (
        await db.execute(
            select(Chunk.id, Chunk.section_path, Chunk.page_from)
            .where(Chunk.document_id == c.document_id, Chunk.section_path.is_not(None))
            .order_by(Chunk.ordinal)
        )
    ).all()
    out: list[ClauseItem] = []
    seen: set[str] = set()
    opens = c.access in ("edit", "read")
    for cid, path, page in rows:
        for raw in str(path).split(" / "):  # a passage holding several headings lists them all
            heading = " ".join(raw.split())[:200]
            if not heading or heading.lower() in seen:
                continue
            seen.add(heading.lower())
            m = _NUMBER.match(heading)
            out.append(
                ClauseItem(
                    number=m[2] if m else None,
                    heading=m[3].strip() if m else heading,
                    page=int(page) if page is not None else None,
                    chunk_id=cid if opens else None,
                )
            )
    return out[:300]
