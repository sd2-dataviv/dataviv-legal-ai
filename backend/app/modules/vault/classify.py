"""Rule-based legal document classification (VLT-06).

Looks at the first ~2,000 characters, where Indian pleadings and orders put their cause title. Rules are
ordered: more specific types first. Model-based classification replaces this in Step 2 behind the same
function, and these rules stay as the fallback.
"""

import re

DOC_TYPES = (
    "petition",
    "written_statement",
    "order",
    "judgment",
    "agreement",
    "notice",
    "affidavit",
    "correspondence",
    "other",
)

_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("affidavit", re.compile(r"\baffidavit\b|\bsolemnly affirm|\bdeponent\b", re.I)),
    ("written_statement", re.compile(r"\bwritten statement\b|\breply on behalf of (the )?respondent", re.I)),
    ("judgment", re.compile(r"\bjudgment\b|\bjudgement\b|\bj\s*u\s*d\s*g\s*m\s*e\s*n\s*t\b", re.I)),
    (
        "order",
        re.compile(r"\border\b.{0,40}\b(dated|passed)\b|^\s*order\s*$|\bcoram\b|\bpresent\s*:", re.I | re.M),
    ),
    (
        "petition",
        re.compile(
            r"\b(writ|civil|criminal|special leave|bail|transfer|review|revision)\s+petition\b"
            r"|\bpetition (under|u/s)\b|\bpetitioner\b|\bplaint\b|\bsuit no\b",
            re.I,
        ),
    ),
    (
        "notice",
        re.compile(r"\blegal notice\b|\bnotice under section\b|\btake notice\b|\bnotice is hereby\b", re.I),
    ),
    (
        "agreement",
        re.compile(
            r"\b(agreement|deed|memorandum of understanding|mou|contract)\b.{0,200}"
            r"\b(between|entered into|made on|executed)\b",
            re.I | re.S,
        ),
    ),
    ("correspondence", re.compile(r"^\s*(from|to|subject|dear)\s*:?\s", re.I | re.M)),
]


# A court's own heading near the top decides first: an order often directs that a written statement or an
# affidavit "be filed", which the rules below would otherwise take as the document's type. "Order XXXIX Rule 1"
# names a provision of the CPC, not a heading.
_HEADING = re.compile(r"^\s*(order|judg(?:e)?ment)\b(?!\s+(?:[ivxlcdm]+|\d+)\b)", re.I | re.M)

# Agreement signals (gap B8). An agreement often mentions an order, a judgment, a petitioner or an affidavit
# near the top ("WHEREAS by order dated ...", "the Licensee shall furnish an affidavit"); the drafting shape of
# a contract outweighs a court word in its recitals.
_CONTRACT_WORD = r"(?:agreement|deed|contract|memorandum of understanding|mou|lease|licen[cs]e|indenture)"
# A short title line naming the instrument, e.g. "SHARE PURCHASE AGREEMENT", "Deed of Assignment"
_TITLE_WORD = re.compile(rf"\b{_CONTRACT_WORD}\b", re.I)
# ...but not the title of a court filing about an agreement
_COURT_TITLE = re.compile(
    r"\b(petition|application|plaint|suit|appeal|affidavit|order|judg(?:e)?ment|written statement|in the .{0,40}court)\b",
    re.I,
)
# Instruments with recitals that are not agreements between parties
_NOT_CONTRACT = re.compile(
    r"\bpower of attorney\b|\bknow all (men|persons) by these presents\b|\bwill and testament\b", re.I
)
_SIGNALS: list[tuple[int, bool, re.Pattern[str]]] = [  # (weight, strong, pattern)
    (
        2,
        True,
        re.compile(
            rf"\bthis\s+(?:[\w&,'-]+\s+){{0,6}}{_CONTRACT_WORD}\b.{{0,120}}?"
            r"\b(is|are|has been)\s+(made|entered into|executed)",
            re.I | re.S,
        ),
    ),
    (1, False, re.compile(r"\bby\s+and\s+between\b", re.I)),
    (1, False, re.compile(r"\bwhereas\b", re.I)),
    (1, False, re.compile(r"\bnow,?\s+therefore\b|\bnow\s+this\s+\w+\s+witness", re.I)),
    (
        1,
        False,
        re.compile(r"\(?hereinafter\s+(?:jointly\s+|collectively\s+)?(?:referred\s+to\s+as|called)\b", re.I),
    ),
    (1, False, re.compile(r"\bin\s+witness\s+whereof\b", re.I)),
]


def _is_title(line: str) -> bool:
    return (
        len(line) <= 90
        and len(line.split()) <= 10
        and not line.endswith((".", ",", ";", ":"))
        and bool(_TITLE_WORD.search(line))
        and not _COURT_TITLE.search(line)
    )


def agreement_score(text: str) -> tuple[int, bool]:
    """How strongly the start of ``text`` reads as a contract: (score, whether a strong signal is present).

    A capitalised title naming the instrument, or "THIS AGREEMENT is made ...", is strong (2 points each);
    "BY AND BETWEEN", "WHEREAS", "NOW THEREFORE", party definitions ("hereinafter referred to as") and
    "IN WITNESS WHEREOF" add 1 each.
    """
    head = text[:3000]
    score, strong = 0, False
    lines = [ln.strip() for ln in head.splitlines() if ln.strip()][:6]
    if any(_is_title(ln) for ln in lines):
        score, strong = 2, True
    for weight, is_strong, pattern in _SIGNALS:
        if pattern.search(head):
            score += weight
            strong = strong or is_strong
    return score, strong


def classify(text: str) -> str:
    head = text[:2000]
    score, strong = agreement_score(text)
    heading = _HEADING.search(head[:600])
    # A court's heading keeps its type unless the text is plainly a contract (title or "is made", and more)
    if strong and score >= (4 if heading else 3):
        return "agreement"
    if heading:
        return "order" if heading[1].lower() == "order" else "judgment"
    if score >= 3 and not _NOT_CONTRACT.search(head[:400]):  # recitals and parties without a title
        return "agreement"
    for doc_type, pattern in _RULES:
        if pattern.search(head):
            return doc_type
    return "other"
