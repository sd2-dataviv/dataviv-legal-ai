"""The small markup drafts are written in (gap C3). Drafts stay plain text, so versions, diffs, redlines and the
live editor work exactly as before; the markup is only *rendered*: in the console's preview, in Word and in the
text sent for signature.

| Write                         | You get                                               |
|-------------------------------|-------------------------------------------------------|
| ``**words**``                 | **bold** words (within one line)                      |
| ``#. Text``                   | a clause numbered automatically: 1., 2., 3. …         |
| ``##. Text``                  | a sub-clause: 1.1, 1.2 …                              |
| ``###. Text``                 | a sub-sub-clause: 1.1.1 …                             |
| ``| a | b |`` on each line    | a table; a line of dashes ``|---|---|`` after the     |
|                               | first row makes that row the heading                  |

The console has the same rules in ``frontend/src/components/draftMarkup.tsx``; keep the two in step.
"""

import re
from dataclasses import dataclass, field

_CLAUSE = re.compile(r"^(#{1,3})\.\s+")
_BOLD = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
_SEPARATOR_CELL = re.compile(r"^:?-{3,}:?$")


@dataclass(frozen=True, slots=True)
class Span:
    text: str
    bold: bool = False


@dataclass(slots=True)
class Para:
    spans: list[Span]
    level: int = 0  # 0 = ordinary paragraph, 1-3 = numbered clause
    number: str | None = None  # "1.", "1.1", "1.1.1"


@dataclass(slots=True)
class Table:
    rows: list[list[list[Span]]] = field(default_factory=list)
    header: bool = False


Block = Para | Table


def spans(text: str) -> list[Span]:
    """``**bold**`` runs within one line; an unmatched ``**`` stays as written."""
    out: list[Span] = []
    pos = 0
    for m in _BOLD.finditer(text):
        if m.start() > pos:
            out.append(Span(text[pos : m.start()]))
        out.append(Span(m.group(1), True))
        pos = m.end()
    if pos < len(text):
        out.append(Span(text[pos:]))
    return out


def clause_level(line: str) -> tuple[int, str]:
    """(level, the text after the marker); level 0 when the line is not a numbered clause."""
    m = _CLAUSE.match(line.lstrip())
    if not m:
        return 0, line
    return len(m.group(1)), line.lstrip()[m.end() :]


def is_table_row(line: str) -> bool:
    s = line.strip()
    return len(s) >= 2 and s.startswith("|") and s.endswith("|")


def cells(line: str) -> list[str]:
    """``| a | b |`` → ["a", "b"]; ``\\|`` is a literal bar inside a cell."""
    inner = line.strip()[1:-1]
    parts = re.split(r"(?<!\\)\|", inner)
    return [p.strip().replace("\\|", "|") for p in parts]


def is_separator(line: str) -> bool:
    return is_table_row(line) and all(_SEPARATOR_CELL.match(c) for c in cells(line) if c) and any(cells(line))


class Numbering:
    """Clause counters: a clause resets the levels below it."""

    def __init__(self) -> None:
        self.counts = [0, 0, 0]

    def next(self, level: int) -> str:
        i = level - 1
        for j in range(i):  # "##." before any "#.": count the missing parents as 1
            if self.counts[j] == 0:
                self.counts[j] = 1
        self.counts[i] += 1
        for j in range(i + 1, 3):
            self.counts[j] = 0
        nums = [str(n) for n in self.counts[: i + 1]]
        return nums[0] + "." if level == 1 else ".".join(nums)


def parse(text: str) -> list[Block]:
    """Blocks in order. Blank lines separate paragraphs and are not blocks themselves."""
    blocks: list[Block] = []
    numbering = Numbering()
    table: Table | None = None
    rows_seen = 0
    for raw in text.splitlines():
        line = raw.rstrip()
        if is_table_row(line):
            if table is None:
                table, rows_seen = Table(), 0
                blocks.append(table)
            if is_separator(line):
                if rows_seen == 1:
                    table.header = True
                continue
            table.rows.append([spans(c) for c in cells(line)])
            rows_seen += 1
            continue
        table = None
        if not line.strip():
            continue
        level, rest = clause_level(line)
        if level:
            blocks.append(Para(spans(rest), level, numbering.next(level)))
        else:
            blocks.append(Para(spans(line.strip())))
    return blocks


def span_text(ss: list[Span]) -> str:
    return "".join(s.text for s in ss)


def to_plain(text: str) -> str:
    """The text as a reader sees it: clause numbers written out, no asterisks, tables as tab-separated rows."""
    out: list[str] = []
    for b in parse(text):
        if isinstance(b, Table):
            out.append("\n".join("\t".join(span_text(c) for c in row) for row in b.rows))
        else:
            body = span_text(b.spans)
            out.append(f"{b.number} {body}" if b.number else body)
    return "\n\n".join(out)
