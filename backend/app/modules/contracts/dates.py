"""Dates, periods and notice arithmetic for contracts (CTR-03). Pure functions, no I/O.

When a rule could go either way, the earlier date wins: a deadline shown a day early is harmless,
a day late is not. "30 working days" is never read as 30 days, for the same reason.
"""

import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Literal

Unit = Literal["days", "months"]
IST = timezone(timedelta(hours=5, minutes=30))  # a fixed offset: no tzdata needed on Windows

_MONTHS = {
    name: i + 1
    for i, names in enumerate(
        [
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ]
    )
    for name in names
}
_M = "(" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\.?"
_SEP = r"[\s,.\-/]*"
_HYPHENS = str.maketrans(dict.fromkeys("\u2010\u2011\u2012\u2212", "-"))
_RANGE = re.compile(r"(?<=[./]\d\d)-(?=\d{1,2}[./])|(?<=[./]\d{4})-(?=\d{1,2}[./])")  # 01/04/26-31/03/27
_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)")
_NUMERIC = re.compile(r"(?<![\d./-])(\d{1,2})([./-])(\d{1,2})\2(\d{4})(?!\d)")  # DD/MM/YYYY (Indian order)
_NUMERIC_SHORT = re.compile(r"(?<![\d./-])(\d{2})([./-])(\d{2})\2(\d{2})(?![\d./-]*\d)")  # 01.04.27
_DAY_FIRST = re.compile(
    rf"(?<!\d)(\d{{1,2}})\s*(?:st|nd|rd|th)?{_SEP}(?:day\s+of\s+)?{_M}{_SEP}(\d{{4}})(?!\d)", re.I
)
_MONTH_FIRST = re.compile(rf"\b{_M}\s+(\d{{1,2}})(?:st|nd|rd|th)?{_SEP}(\d{{4}})(?!\d)", re.I)


def today() -> date:
    return datetime.now(IST).date()


def _date(y: str, m: int, d: str) -> date | None:
    try:
        return date(int(y), m, int(d))
    except ValueError:
        return None


def find_dates(text: str) -> list[date]:
    """Every full calendar date written in the text (a month and year alone is not a date)."""
    text = _RANGE.sub(" - ", text.translate(_HYPHENS))
    found = [_date(m[1], int(m[2]), m[3]) for m in _ISO.finditer(text)]
    found += [_date(m[4], int(m[3]), m[1]) for m in _NUMERIC.finditer(text)]
    found += [_date(f"20{m[4]}", int(m[3]), m[1]) for m in _NUMERIC_SHORT.finditer(text)]
    found += [_date(m[3], _MONTHS[m[2].lower()], m[1]) for m in _DAY_FIRST.finditer(text)]
    found += [_date(m[3], _MONTHS[m[1].lower()], m[2]) for m in _MONTH_FIRST.finditer(text)]
    return sorted({d for d in found if d is not None})


# --------------------------------------------------------------------------- periods


@dataclass(frozen=True)
class Period:
    count: int
    unit: Unit


_ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen"
).split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_WORDS = {w: i for i, w in enumerate(_ONES) if i} | {w: 20 + 10 * i for i, w in enumerate(_TENS)}
_UNITS: dict[str, tuple[int, Unit]] = {
    "day": (1, "days"),
    "week": (7, "days"),
    "fortnight": (14, "days"),
    "month": (1, "months"),
    "quarter": (3, "months"),
    "year": (12, "months"),
}
_WORD = "|".join(sorted(_WORDS, key=len, reverse=True))
_BELOW_100 = rf"(?:{_WORD})(?:[\s-]+(?:{_WORD}))?"
_NUMBER_WORDS = rf"(?:(?:a|{_WORD})[\s-]+)?hundred(?:[\s-]+(?:and[\s-]+)?{_BELOW_100})?|{_BELOW_100}"
_PERIOD = re.compile(
    rf"(?<![\w,.])(?:(\d{{1,4}})|({_NUMBER_WORDS}))\s*(?:\([^)]{{1,40}}\)\s*)?"
    r"(?:(calendar|clear|full|working|business|court)\s+)?(day|week|fortnight|month|quarter|year)s?\b",
    re.I,
)


def _count(digits: str | None, words: str | None) -> int:
    if digits:
        return int(digits)
    total = 0
    for w in re.findall(r"[a-z]+", (words or "").lower()):
        total = max(total, 1) * 100 if w == "hundred" else total + _WORDS.get(w, 0)  # "a", "and" add nothing
    return total


@dataclass(frozen=True)
class Found:
    period: Period | None  # None: written in working, business or court days
    start: int
    end: int


def find_periods(text: str) -> list[Found]:
    """Every period in the text: "eleven (11) months", "90 days", "two years and six months".

    Working, business and court days depend on a holiday calendar, so they have no value, not a guess.
    """
    text = text.translate(_HYPHENS)
    out: list[Found] = []
    for m in _PERIOD.finditer(text):
        if out and m.start() < out[-1].end:
            continue  # the "six months" of "two years and six months", already counted
        size, unit = _UNITS[m[4].lower()]
        total, end = _count(m[1], m[2]) * size, m.end()
        rest = re.match(r"\s*(?:,|and)\s*", text[end:], re.I)
        if unit == "months" and rest:
            n = _PERIOD.match(text, end + rest.end())
            if n is not None and _UNITS[n[4].lower()][1] == "months" and n[4].lower() != m[4].lower():
                total, end = total + _count(n[1], n[2]) * _UNITS[n[4].lower()][0], n.end()
        holidays = (m[3] or "").lower() in ("working", "business", "court")
        out.append(Found(Period(total, unit) if total and not holidays else None, m.start(), end))
    return out


def parse_period(text: str) -> Period | None:
    """The first period in the text."""
    found = find_periods(text)
    return found[0].period if found else None


def notice_period(text: str) -> Period | None:
    """The period that belongs to the word "notice": ninety days in "renews for one year unless either party
    gives ninety days' notice". Without that word, only a lone period counts."""
    found = find_periods(text)
    words = [m.span() for m in re.finditer(r"\bnotices?\b", text, re.I)]
    if not words:
        return found[0].period if len(found) == 1 else None

    def distance(f: Found) -> int:
        return min(start - f.end if start >= f.end else f.start - end for start, end in words)

    return min(found, key=distance).period if found else None


def shift(d: date, count: int, unit: Unit) -> date:
    """Move by days or calendar months; the 31st becomes the last day of a shorter month."""
    if unit == "days":
        return d + timedelta(days=count)
    y, m = divmod(d.year * 12 + d.month - 1 + count, 12)
    return date(y, m + 1, min(d.day, monthrange(y, m + 1)[1]))


def end_of_term(start: date, period: Period) -> date:
    """Last day of a term: 11 months from 1 April 2026 ends on 28 February 2027."""
    return shift(start, period.count, period.unit) - timedelta(days=1)


def notice_deadline(expiry: date | None, count: int | None, unit: str | None) -> date | None:
    """The last day to give notice before the term ends."""
    if expiry is None or not count or unit not in ("days", "months"):
        return None
    return shift(expiry, -count, "days" if unit == "days" else "months")


# --------------------------------------------------------------------------- where a contract stands

# pending = not signed yet (its stage says how far it has got); the others follow from its dates
State = Literal["pending", "active", "expiring", "expired", "check_renewal", "terminated", "no_end_date"]


def contract_state(
    expiry: date | None,
    renewal: str | None,
    terminated_on: date | None,
    now: date,
    expiring_days: int,
    stage: str = "signed",
) -> State:
    if stage != "signed":
        return "pending"
    if terminated_on is not None:
        if terminated_on <= now:
            return "terminated"
        # Terminated from a later day: it ends then, whatever its term or renewal clause says (gap B3)
        expiry, renewal = terminated_on, "none"
    if expiry is None:
        return "no_end_date"
    if (
        expiry < now
    ):  # an auto-renewing contract has probably rolled over: someone must enter the new end date
        return "check_renewal" if renewal == "auto" else "expired"
    return "expiring" if (expiry - now).days <= expiring_days else "active"
