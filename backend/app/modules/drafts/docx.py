"""Word export of a draft (gaps C2, C3). Standard library only, like ``assistant.docx`` (ADR-011).

- The draft's markup is rendered: ``**bold**``, tables, and clauses numbered by Word itself (a real multi-level
  list: 1. / 1.1 / 1.1.1), so a clause added in Word renumbers the rest, as lawyers expect.
- With an earlier version given, the changes since that version are written as Word *tracked changes*
  (``w:ins`` / ``w:del``, including whole paragraphs and table rows), and change tracking is switched on in the
  file, so the other side's edits come back tracked as well. Importing their file as a new version
  (``docx_import``) and comparing versions completes the round trip.
- ``[placeholders]`` are highlighted; a signature block with invisible anchors is added for e-signature.
"""

import difflib
import io
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime
from xml.sax.saxutils import escape, quoteattr

from app.modules.drafts import markup
from app.modules.drafts.markup import Span

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_PLACEHOLDER = re.compile(r"(\[[^\[\]\n]*[A-Za-z][^\[\]\n]*\])")
_TOKEN = re.compile(r"\d+(?:[.,]\d+)*|\s+|\w+|[^\w\s]")  # "5,00,000" is one word
PAGE_WIDTH = 9026  # A4 less two 1-inch margins, in twentieths of a point

_CT = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
<Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>
<Override PartName="/word/settings.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml"/>
</Types>"""
_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""
_DOC_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" Target="numbering.xml"/>
<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/settings" Target="settings.xml"/>
</Relationships>"""
# Paragraphs the export adds around the draft (title, approval stamp, sources, signatures, footer) carry this
# style, so a file sent back and imported (docx_import) yields the draft's own text only.
STAMP = "DatavivExportNote"

_STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{W}"><w:docDefaults><w:rPrDefault><w:rPr>
<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Calibri" w:cs="Mangal"/><w:sz w:val="22"/><w:szCs w:val="22"/>
<w:lang w:val="en-IN"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="264" w:lineRule="auto"/>
</w:pPr></w:pPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>
<w:style w:type="paragraph" w:customStyle="1" w:styleId="{STAMP}"><w:name w:val="Dataviv export note"/>
<w:basedOn w:val="Normal"/></w:style>
</w:styles>"""


def _level(ilvl: int, text: str, left: int, hanging: int) -> str:
    return (
        f'<w:lvl w:ilvl="{ilvl}"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="{text}"/>'
        f'<w:lvlJc w:val="left"/><w:pPr><w:ind w:left="{left}" w:hanging="{hanging}"/></w:pPr></w:lvl>'
    )


_NUMBERING = (
    f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:numbering xmlns:w="{W}">'
    '<w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="multilevel"/>'
    + _level(0, "%1.", 567, 567)
    + _level(1, "%1.%2", 1134, 567)
    + _level(2, "%1.%2.%3", 1814, 680)
    + '</w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>'
)


def _settings(track: bool) -> str:
    return (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:settings xmlns:w="{W}">'
        + ("<w:trackRevisions/>" if track else "")
        + '<w:defaultTabStop w:val="720"/><w:compat><w:compatSetting w:name="compatibilityMode" '
        'w:uri="http://schemas.microsoft.com/office/word" w:val="15"/></w:compat></w:settings>'
    )


class _Revisions:
    """Unique ids, one author and one date for every tracked change in the file."""

    def __init__(self, author: str, date: datetime | None) -> None:
        self.n = 0
        self.author = author
        self.date = (date or datetime(2026, 1, 1)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def attrs(self) -> str:
        self.n += 1
        return f'w:id="{self.n}" w:author={quoteattr(self.author)} w:date="{self.date}"'


def _run(
    text: str,
    *,
    bold: bool = False,
    size: int | None = None,
    colour: str | None = None,
    highlight: bool = False,
    deleted: bool = False,
) -> str:
    props = ("<w:b/>" if bold else "") + (f'<w:color w:val="{colour}"/>' if colour else "")
    props += f'<w:sz w:val="{size}"/>' if size else ""
    props += '<w:highlight w:val="yellow"/>' if highlight else ""
    tag = "w:delText" if deleted else "w:t"
    rpr = f"<w:rPr>{props}</w:rPr>" if props else ""
    return f'<w:r>{rpr}<{tag} xml:space="preserve">{escape(text)}</{tag}></w:r>'


def _runs(text: str, bold: bool, *, deleted: bool = False) -> str:
    """One run per piece, with [placeholders] highlighted."""
    return "".join(
        _run(part, bold=bold, highlight=bool(_PLACEHOLDER.fullmatch(part)), deleted=deleted)
        for part in _PLACEHOLDER.split(text)
        if part
    )


def _para(
    runs: str,
    *,
    level: int = 0,
    mark: str = "",
    after: int | None = None,
    align: str = "",
    stamp: bool = False,
) -> str:
    """A paragraph; ``mark`` is a tracked insertion or deletion of the paragraph itself (its pilcrow)."""
    ppr = f'<w:pStyle w:val="{STAMP}"/>' if stamp else ""
    ppr += f'<w:numPr><w:ilvl w:val="{level - 1}"/><w:numId w:val="1"/></w:numPr>' if level else ""
    ppr += f'<w:spacing w:after="{after}"/>' if after is not None else ""
    ppr += f'<w:jc w:val="{align}"/>' if align else ""
    ppr += f"<w:rPr>{mark}</w:rPr>" if mark else ""
    return f"<w:p>{f'<w:pPr>{ppr}</w:pPr>' if ppr else ''}{runs}</w:p>"


# --------------------------------------------------------------------------- what changed, line by line


@dataclass(slots=True)
class _Item:
    op: str  # equal | insert | delete | modify
    old: str | None
    new: str | None

    @property
    def shown(self) -> str:
        return (self.new if self.new is not None else self.old) or ""


def _similar(a: str, b: str) -> bool:
    if markup.is_table_row(a) != markup.is_table_row(b):
        return False
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    return sm.quick_ratio() >= 0.5 and sm.ratio() >= 0.5


def _pair(olds: list[str], news: list[str]) -> list[_Item]:
    """A replaced block: lines that are still recognisably the same become word-level changes."""
    if len(olds) * len(news) > 40_000:  # very large rewrite: whole lines out, whole lines in
        return [_Item("delete", o, None) for o in olds] + [_Item("insert", None, n) for n in news]
    out: list[_Item] = []
    j = 0
    for o in olds:
        match = next((k for k in range(j, len(news)) if _similar(o, news[k])), None)
        if match is None:
            out.append(_Item("delete", o, None))
            continue
        out.extend(_Item("insert", None, n) for n in news[j:match])
        out.append(_Item("modify", o, news[match]))
        j = match + 1
    out.extend(_Item("insert", None, n) for n in news[j:])
    return out


def _items(old: str | None, new: str) -> list[_Item]:
    b = new.splitlines()
    if old is None:
        return [_Item("equal", line, line) for line in b]
    a = old.splitlines()
    out: list[_Item] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            out.extend(_Item("equal", a[i], b[j]) for i, j in zip(range(i1, i2), range(j1, j2), strict=True))
        elif tag == "delete":
            out.extend(_Item("delete", a[i], None) for i in range(i1, i2))
        elif tag == "insert":
            out.extend(_Item("insert", None, b[j]) for j in range(j1, j2))
        else:
            out.extend(_pair(a[i1:i2], b[j1:j2]))
    return out


# --------------------------------------------------------------------------- rendering


def _tokens(ss: list[Span]) -> list[tuple[str, bool]]:
    return [(t, s.bold) for s in ss for t in _TOKEN.findall(s.text)]


def _grouped(tokens: list[tuple[str, bool]]) -> list[tuple[str, bool]]:
    out: list[tuple[str, bool]] = []
    for t, b in tokens:
        if out and out[-1][1] == b:
            out[-1] = (out[-1][0] + t, b)
        else:
            out.append((t, b))
    return out


def _content(op: str, old: list[Span] | None, new: list[Span] | None, rev: _Revisions | None) -> str:
    """The runs of one paragraph or cell: plain, all inserted, all deleted, or word-level changes."""

    def plain(ss: list[Span]) -> str:
        return "".join(_runs(t, b) for t, b in _grouped(_tokens(ss)))

    def ins(tokens: list[tuple[str, bool]]) -> str:
        if not tokens or rev is None:
            return "".join(_runs(t, b) for t, b in _grouped(tokens))
        return f"<w:ins {rev.attrs()}>" + "".join(_runs(t, b) for t, b in _grouped(tokens)) + "</w:ins>"

    def dele(tokens: list[tuple[str, bool]]) -> str:
        if not tokens or rev is None:
            return ""
        return (
            f"<w:del {rev.attrs()}>"
            + "".join(_runs(t, b, deleted=True) for t, b in _grouped(tokens))
            + "</w:del>"
        )

    if op == "equal":
        return plain(new or [])
    if op == "insert":
        return ins(_tokens(new or []))
    if op == "delete":
        return dele(_tokens(old or []))
    ta, tb = _tokens(old or []), _tokens(new or [])
    parts: list[str] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ta, tb, autojunk=False).get_opcodes():
        if tag == "equal":
            parts.append("".join(_runs(t, b) for t, b in _grouped(tb[j1:j2])))
        if tag in ("delete", "replace"):
            parts.append(dele(ta[i1:i2]))
        if tag in ("insert", "replace"):
            parts.append(ins(tb[j1:j2]))
    return "".join(parts)


def _mark(op: str, rev: _Revisions | None) -> str:
    if rev is None or op not in ("insert", "delete"):
        return ""
    return f"<w:{'ins' if op == 'insert' else 'del'} {rev.attrs()}/>"


def _paragraph(item: _Item, rev: _Revisions | None) -> str:
    new_level, new_rest = markup.clause_level(item.new) if item.new is not None else (0, "")
    old_level, old_rest = markup.clause_level(item.old) if item.old is not None else (0, "")
    level = new_level if item.new is not None else old_level
    old_spans = markup.spans(old_rest.strip()) if item.old is not None else None
    new_spans = markup.spans(new_rest.strip()) if item.new is not None else None
    return _para(_content(item.op, old_spans, new_spans, rev), level=level, mark=_mark(item.op, rev))


def _table(items: list[_Item], rev: _Revisions | None) -> str:
    header = False
    rows: list[tuple[_Item, list[str] | None, list[str] | None]] = []
    for it in items:
        if markup.is_separator(it.shown):
            header = header or len(rows) == 1
            continue
        old_cells = markup.cells(it.old) if it.old is not None and markup.is_table_row(it.old) else None
        new_cells = markup.cells(it.new) if it.new is not None and markup.is_table_row(it.new) else None
        if (
            it.op == "modify"
            and old_cells is not None
            and new_cells is not None
            and len(old_cells) != len(new_cells)
        ):
            rows.append((_Item("delete", it.old, None), old_cells, None))  # a column added or taken away
            rows.append((_Item("insert", None, it.new), None, new_cells))
        else:
            rows.append((it, old_cells, new_cells))
    if not rows:
        return ""
    ncols = max(len(o or n or []) for _, o, n in rows) or 1
    width = PAGE_WIDTH // ncols
    border = '<w:{0} w:val="single" w:sz="4" w:space="0" w:color="8C96A3"/>'
    borders = "".join(border.format(s) for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
    out = [
        f'<w:tbl><w:tblPr><w:tblW w:w="{PAGE_WIDTH}" w:type="dxa"/><w:tblBorders>{borders}</w:tblBorders>'
        '<w:tblLayout w:type="fixed"/><w:tblCellMar><w:left w:w="100" w:type="dxa"/>'
        '<w:right w:w="100" w:type="dxa"/></w:tblCellMar></w:tblPr><w:tblGrid>'
        + f'<w:gridCol w:w="{width}"/>' * ncols
        + "</w:tblGrid>"
    ]
    for i, (it, old_cells, new_cells) in enumerate(rows):
        is_header = header and i == 0
        trpr = ("<w:tblHeader/>" if is_header else "") + _mark(it.op, rev)
        tr = [f"<w:tr>{f'<w:trPr>{trpr}</w:trPr>' if trpr else ''}"]
        for c in range(ncols):
            o = old_cells[c] if old_cells is not None and c < len(old_cells) else None
            n = new_cells[c] if new_cells is not None and c < len(new_cells) else None
            os_ = markup.spans(o) if o is not None else None
            ns = markup.spans(n) if n is not None else None
            if is_header:
                os_ = [Span(s.text, True) for s in os_] if os_ is not None else None
                ns = [Span(s.text, True) for s in ns] if ns is not None else None
            op = it.op
            if op == "modify" and (o is None or n is None):
                op = "insert" if o is None else "delete"
            runs = _content(op, os_ or [], ns or [], rev) if (os_ or ns) else ""
            tr.append(
                f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/></w:tcPr>{_para(runs, after=0)}</w:tc>'
            )
        tr.append("</w:tr>")
        out.append("".join(tr))
    out.append("</w:tbl>")
    return "".join(out)


def body_xml(old: str | None, new: str, rev: _Revisions | None) -> list[str]:
    """The draft's own paragraphs and tables, with tracked changes when ``old`` is given."""
    out: list[str] = []
    table: list[_Item] = []

    def flush() -> None:
        if table:
            out.append(_table(table, rev))
            out.append(_para("", after=0))  # Word needs a paragraph between two tables
            table.clear()

    for it in _items(old, new):
        if markup.is_table_row(it.shown):
            table.append(it)
            continue
        flush()
        if not it.shown.strip():
            continue
        out.append(_paragraph(it, rev))
    flush()
    return out


def build_draft_docx(
    title: str,
    status: str,
    content: str,
    *,
    sources: list[str],
    note: str,
    signatures: list[tuple[str, str, str]] | None = None,
    changes_since: tuple[str, str, str, datetime | None] | None = None,
) -> bytes:
    """``changes_since``: (earlier text, a line saying which versions, author, date) to show as tracked changes.
    ``signatures``: (signer label, signature anchor, date anchor) per signer, anchors in white (Step 2e)."""
    rev = _Revisions(changes_since[2], changes_since[3]) if changes_since else None
    body = [
        _para(_run(title, bold=True, size=32), after=60, stamp=True),
        _para(_run(status, size=18, colour="5E6878"), stamp=True),
    ]
    if changes_since:
        body.append(_para(_run(changes_since[1], size=18, colour="5E6878"), stamp=True))
    body += body_xml(changes_since[0] if changes_since else None, content, rev)
    if sources:
        body.append(_para(_run("Sources", bold=True, size=24), after=60, stamp=True))
        body.extend(_para(_run(s, size=18), after=40, stamp=True) for s in sources)
    if signatures:
        body.append(_para(_run("Signatures", bold=True, size=24), after=120, stamp=True))
        for label, sign_anchor, date_anchor in signatures:
            body.append(_para(_run(label, bold=True, size=20), after=360, stamp=True))
            body.append(
                _para(
                    _run("Signature: ", size=20) + _run(sign_anchor, size=20, colour="FFFFFF"),
                    after=200,
                    stamp=True,
                )
            )
            body.append(
                _para(
                    _run("Date: ", size=20) + _run(date_anchor, size=20, colour="FFFFFF"),
                    after=360,
                    stamp=True,
                )
            )
    if note:
        body.append(_para(_run(note, size=16, colour="5E6878"), stamp=True))
    xml = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="{W}"><w:body>'
        + "".join(body)
        + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'  # A4
        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="708" w:footer="708" w:gutter="0"/>'
        "</w:sectPr></w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CT)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("word/_rels/document.xml.rels", _DOC_RELS)
        z.writestr("word/document.xml", xml)
        z.writestr("word/styles.xml", _STYLES)
        z.writestr("word/numbering.xml", _NUMBERING)
        z.writestr("word/settings.xml", _settings(changes_since is not None))
    return buf.getvalue()
