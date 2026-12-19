"""Ask the contract register a question (CTR-09): "Which leases end before June?", "Who must we notify this month?"

The model sees the register rows the caller can open, not the documents: each row's state, days left and last
day to give notice are worked out by the app, so the model reads dates instead of counting them. Every
contract it mentions is cited [S1]; a date in the answer that no cited contract holds is flagged.
"""

import re
from collections import Counter
from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit
from app.core.errors import TooManyRequests, Unavailable
from app.core.llm import LLMError, Message, gateway_for
from app.core.models import Firm
from app.core.security import Principal
from app.modules.contracts import service
from app.modules.contracts.dates import find_dates, today
from app.modules.contracts.schemas import AskIn, AskOut, AskSource, ContractOut

MAX_CONTRACTS = 120
STATE_LABEL = {
    "active": "Active",
    "expiring": "Ending soon",
    "expired": "Expired",
    "check_renewal": "Past its end date and renews automatically: check whether it was renewed",
    "terminated": "Terminated",
    "no_end_date": "No end date",
}
RENEWAL_LABEL = {"auto": "Automatic", "option": "By agreement", "none": "No renewal"}
_CITE = re.compile(r"\[([^\]]*S\d+[^\]]*)\]")
_REF = re.compile(r"S\d+")
_PAREN_CITE = re.compile(r"\((\s*S\d+(?:\s*[,;]\s*S\d+)*\s*)\)")
_WORD = re.compile(r"[a-z0-9]{3,}")
_SPACES = re.compile(r"[\u00a0\u2007\u2009\u202f]")

SYSTEM = (
    "You answer questions about a law firm's contract register. Use only the contract records given. "
    "The app has already worked out each contract's state, the days left and the last day to give notice: "
    "use those fields and never count days or months yourself. Cite every contract you mention with its id "
    "in square brackets, like [S2]. If the records do not answer the question, say so plainly. Be brief; "
    "when you name several contracts, use a short list. Write dates as 31 Dec 2026."
)


def _day(d: date | None) -> str:
    return f"{d.day} {d:%b %Y}" if d else "not stated"


def record(ref: str, c: ContractOut) -> str:
    ends = _day(c.expiry_date)
    if c.expiry_date and c.days_left is not None:
        ends += f" ({'in ' + str(c.days_left) + ' days' if c.days_left >= 0 else str(-c.days_left) + ' days ago'})"
    notice = "not stated"
    if c.notice_count and c.notice_unit:
        notice = f"{c.notice_count} {c.notice_unit}; last day to give notice: {_day(c.notice_deadline)}"
    lines = [
        f"Contract: {c.title}",
        f"Matter: {c.matter_title}",
        f"Parties: {(c.parties or 'not stated')[:300]}",
        f"Value: {c.value or 'not stated'}",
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
    return f'<source id="{ref}">\n' + "\n".join(lines) + "\n</source>"


def pick(contracts: list[ContractOut], question: str) -> list[ContractOut]:
    """All of them when they fit; otherwise the ones sharing words with the question, then the soonest to end."""
    if len(contracts) <= MAX_CONTRACTS:
        return contracts
    words = set(_WORD.findall(question.lower()))

    def score(c: ContractOut) -> int:
        text = " ".join(filter(None, (c.title, c.matter_title, c.parties, c.notes, c.term, c.value))).lower()
        return len(words & set(_WORD.findall(text)))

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


def odd_dates(answer: str, sources: list[ContractOut]) -> list[date]:
    """Dates the answer gives that none of its cited contracts holds: the model may have counted."""
    known: set[date] = {today()}
    for c in sources:
        known |= {d for d in (c.effective_date, c.expiry_date, c.notice_deadline, c.terminated_on) if d}
    flat = _SPACES.sub(" ", answer)  # models write "31\u202fDec\u202f2026"
    return sorted({d for d in find_dates(flat) if d not in known})


async def ask(db: AsyncSession, p: Principal, body: AskIn) -> AskOut:
    everything = await service.list_contracts(db, p, body.matter_id, None, None)
    chosen = pick(everything, body.question)
    refs = {f"S{i + 1}": c for i, c in enumerate(chosen)}
    if not chosen:
        return AskOut(
            answer="There are no contracts on the register for the matters you can open.",
            sources=[],
            considered=0,
            total=0,
            model=None,
            note=None,
            odd_dates=[],
        )
    states = Counter(STATE_LABEL[c.state].split(":")[0] for c in everything)
    totals = ", ".join(f"{k}: {v}" for k, v in states.items())
    note = (
        f"The register has {len(everything)} contracts; the {len(chosen)} closest to your question were read."
        if len(chosen) < len(everything)
        else None
    )
    user = (
        f"Today is {_day(today())}.\nRegister totals: {len(everything)} contracts ({totals}).\n"
        + (f"{note}\n" if note else "")
        + "\n"
        + "\n\n".join(record(r, c) for r, c in refs.items())
        + f"\n\nQuestion: {body.question.strip()}"
    )
    firm = await db.get(Firm, p.firm_id)
    try:
        completion = await gateway_for(firm.model_policy if firm else {}).complete(
            "qa", [Message("system", SYSTEM), Message("user", user)], max_tokens=2000
        )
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
        )
        for r in used
    ]
    await audit.record(
        db,
        p,
        "contracts.ask",
        "contract_register",
        None,
        body.matter_id,
        {"considered": len(chosen), "cited": len(used), "model": completion.model},
    )
    return AskOut(
        answer=answer,
        sources=sources,
        considered=len(chosen),
        total=len(everything),
        model=completion.model,
        note=note,
        odd_dates=odd_dates(answer, [refs[r] for r in used]),
    )
