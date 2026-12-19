"""Open a Word file as draft text (gap C2). Standard library only (ADR-011), like the Vault's extractor.

What comes across, in the draft markup (``markup.py``):
- paragraphs, bold words (``**bold**``), headings (bold);
- Word's automatic numbering: decimal lists become numbered clauses (``#.`` / ``##.`` / ``###.``), so they keep
  renumbering in the draft; lettered and roman lists are written out as (a), (i); bullets as "•";
- tables, as ``| a | b |`` rows (a heading row when Word marks one, or when it is all bold);
- tracked changes in the file are *accepted* (insertions kept, deletions dropped) and counted, so the lawyer
  knows; comments in the file are counted but not imported.

Pictures, footnotes, headers and footers are not imported.
"""

import io
import re
import zipfile
from dataclasses import dataclass, field
from xml.etree import ElementTree as ET

from app.core.errors import Unprocessable
from app.modules.drafts.docx import STAMP

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MAX_XML_BYTES = (
    30 << 20
)  # uncompressed document.xml; a larger file is refused (and protects against zip bombs)
MAX_CHARS = 200_000  # the longest draft text


@dataclass(slots=True)
class Imported:
    text: str
    insertions: int = 0  # tracked insertions accepted
    deletions: int = 0  # tracked deletions applied
    comments: int = 0  # Word comments not imported
    notes: list[str] = field(default_factory=list)

    def summary(self) -> str:
        """For the version note: what happened to tracked changes and comments in the file."""
        parts = []
        changes = self.insertions + self.deletions
        if changes:
            parts.append(f"{changes} tracked change{'s' if changes != 1 else ''} in the file accepted")
        if self.comments:
            parts.append(f"{self.comments} Word comment{'s' if self.comments != 1 else ''} not imported")
        return "; ".join(parts)


def _on(el: ET.Element | None) -> bool:
    """A Word on/off property such as <w:b/>, <w:b w:val="0"/>."""
    if el is None:
        return False
    return el.get(f"{_W}val", "true").lower() not in ("0", "false", "off", "none")


def _roman(n: int) -> str:
    out = ""
    for value, letters in (
        (1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"),
        (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i"),
    ):  # fmt: skip
        while n >= value:
            out, n = out + letters, n - value
    return out


def _letters(n: int) -> str:
    out = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        out = chr(97 + r) + out
    return out


class _Numbering:
    """numId → list formats per level, and the running counters for lettered and roman lists."""

    def __init__(self, xml: bytes | None) -> None:
        self.formats: dict[str, dict[int, str]] = {}
        self.counts: dict[str, list[int]] = {}
        if not xml:
            return
        root = ET.fromstring(xml)  # noqa: S314 - stdlib parser, as in vault.extract; size checked first
        abstract: dict[str, dict[int, str]] = {}
        for a in root.iter(f"{_W}abstractNum"):
            levels: dict[int, str] = {}
            for lvl in a.iter(f"{_W}lvl"):
                fmt = lvl.find(f"{_W}numFmt")
                levels[int(lvl.get(f"{_W}ilvl", "0"))] = (
                    fmt.get(f"{_W}val", "decimal") if fmt is not None else "decimal"
                )
            abstract[a.get(f"{_W}abstractNumId", "")] = levels
        for num in root.iter(f"{_W}num"):
            ref = num.find(f"{_W}abstractNumId")
            if ref is not None:
                self.formats[num.get(f"{_W}numId", "")] = abstract.get(ref.get(f"{_W}val", ""), {})

    def prefix(self, num_id: str, ilvl: int) -> str:
        if num_id in ("", "0"):
            return ""
        fmt = self.formats.get(num_id, {}).get(ilvl, "decimal")
        counts = self.counts.setdefault(num_id, [0] * 9)
        ilvl = max(0, min(ilvl, 8))
        counts[ilvl] += 1
        for j in range(ilvl + 1, 9):
            counts[j] = 0
        n = counts[ilvl]
        if fmt == "decimal" or fmt == "decimalZero":
            return "#" * min(ilvl + 1, 3) + ". "
        if fmt == "bullet":
            return "• "
        if fmt == "lowerLetter":
            return f"({_letters(n)}) "
        if fmt == "upperLetter":
            return f"({_letters(n).upper()}) "
        if fmt == "lowerRoman":
            return f"({_roman(n)}) "
        if fmt == "upperRoman":
            return f"({_roman(n).upper()}) "
        return ""


class _Styles:
    """Paragraph styles that number or embolden their paragraphs (e.g. headings linked to a list)."""

    def __init__(self, xml: bytes | None) -> None:
        self.numbering: dict[str, tuple[str, int]] = {}
        self.bold: set[str] = set()
        if not xml:
            return
        root = ET.fromstring(xml)  # noqa: S314 - see _Numbering
        for st in root.iter(f"{_W}style"):
            sid = st.get(f"{_W}styleId", "")
            name = st.find(f"{_W}name")
            label = (name.get(f"{_W}val", "") if name is not None else sid).lower()
            if label.startswith("heading") or label == "title":
                self.bold.add(sid)
            rpr = st.find(f"{_W}rPr")
            if rpr is not None and _on(rpr.find(f"{_W}b")):
                self.bold.add(sid)
            numpr = st.find(f"{_W}pPr/{_W}numPr")
            if numpr is not None:
                num = numpr.find(f"{_W}numId")
                lvl = numpr.find(f"{_W}ilvl")
                if num is not None:
                    self.numbering[sid] = (
                        num.get(f"{_W}val", ""),
                        int(lvl.get(f"{_W}val", "0")) if lvl is not None else 0,
                    )


class _Reader:
    def __init__(self, numbering: _Numbering, styles: _Styles) -> None:
        self.numbering = numbering
        self.styles = styles
        self.insertions = 0
        self.deletions = 0

    def _runs(self, el: ET.Element, bold_para: bool, out: list[tuple[str, bool]]) -> None:
        for child in el:
            tag = child.tag
            if tag in (f"{_W}del", f"{_W}moveFrom"):
                self.deletions += 1
                continue
            if tag in (f"{_W}ins", f"{_W}moveTo"):
                self.insertions += 1
                self._runs(child, bold_para, out)
            elif tag == f"{_W}r":
                rpr = child.find(f"{_W}rPr")
                bold = bold_para or (rpr is not None and _on(rpr.find(f"{_W}b")))
                for node in child:
                    if node.tag == f"{_W}t" and node.text:
                        out.append((node.text, bold))
                    elif node.tag == f"{_W}tab":
                        out.append(("\t", bold))
                    elif node.tag in (f"{_W}br", f"{_W}cr"):
                        out.append((" ", bold))
                    elif node.tag == f"{_W}noBreakHyphen":
                        out.append(("-", bold))
            elif tag in (f"{_W}hyperlink", f"{_W}smartTag", f"{_W}fldSimple", f"{_W}customXml"):
                self._runs(child, bold_para, out)
            elif tag == f"{_W}sdt":
                content = child.find(f"{_W}sdtContent")
                if content is not None:
                    self._runs(content, bold_para, out)

    @staticmethod
    def _markup(pieces: list[tuple[str, bool]]) -> str:
        """Bold pieces become **…**, with the spaces kept outside the asterisks."""
        merged: list[tuple[str, bool]] = []
        for t, b in pieces:
            if merged and merged[-1][1] == b:
                merged[-1] = (merged[-1][0] + t, b)
            else:
                merged.append((t, b))
        out = []
        for t, b in merged:
            core = t.strip()
            if b and core:
                lead = t[: len(t) - len(t.lstrip())]
                tail = t[len(t.rstrip()) :]
                out.append(f"{lead}**{core}**{tail}")
            else:
                out.append(t)
        return "".join(out)

    def paragraph(self, p: ET.Element, *, in_table: bool = False) -> tuple[str, bool]:
        """(text in markup, whether every word is bold)."""
        ppr = p.find(f"{_W}pPr")
        style = ""
        num_id, ilvl = "", 0
        if ppr is not None:
            ps = ppr.find(f"{_W}pStyle")
            style = ps.get(f"{_W}val", "") if ps is not None else ""
            numpr = ppr.find(f"{_W}numPr")
            if numpr is not None:
                n = numpr.find(f"{_W}numId")
                lv = numpr.find(f"{_W}ilvl")
                num_id = n.get(f"{_W}val", "") if n is not None else ""
                ilvl = int(lv.get(f"{_W}val", "0")) if lv is not None else 0
        if style == STAMP:  # our own export's title, stamp and notes: not the draft's text
            return "", False
        if not num_id and style in self.styles.numbering:
            num_id, ilvl = self.styles.numbering[style]
        pieces: list[tuple[str, bool]] = []
        self._runs(p, style in self.styles.bold, pieces)
        text = "".join(t for t, _ in pieces)
        if not text.strip():
            return "", False
        all_bold = all(b for t, b in pieces if t.strip())
        body = self._markup(pieces).strip()
        if in_table:
            return body.replace("|", "\\|"), all_bold
        prefix = self.numbering.prefix(num_id, ilvl) if num_id else ""
        return prefix + body, all_bold

    def table(self, tbl: ET.Element) -> list[str]:
        rows: list[str] = []
        header = False
        for tr in tbl.findall(f"{_W}tr"):
            trpr = tr.find(f"{_W}trPr")
            if trpr is not None and trpr.find(f"{_W}del") is not None:
                self.deletions += 1  # a row deleted with change tracking on
                continue
            cells: list[str] = []
            bolds: list[bool] = []
            for tc in tr.findall(f"{_W}tc"):
                texts = []
                cell_bold = True
                for p in tc.iter(f"{_W}p"):
                    t, b = self.paragraph(p, in_table=True)
                    if t:
                        texts.append(t)
                        cell_bold = cell_bold and b
                cells.append(" ".join(texts))
                bolds.append(cell_bold and bool(texts))
            if not cells:
                continue
            if not rows:
                marked = trpr is not None and trpr.find(f"{_W}tblHeader") is not None
                header = marked or (all(bolds) and any(cells))
                if header:
                    cells = [c.replace("**", "") for c in cells]
            first = not rows
            rows.append("| " + " | ".join(cells) + " |")
            if first and header:
                rows.append("|" + "---|" * len(cells))
        return rows

    def blocks(self, container: ET.Element) -> list[str]:
        out: list[str] = []
        for child in container:
            if child.tag == f"{_W}p":
                text, _ = self.paragraph(child)
                if text:
                    out.append(text)
            elif child.tag == f"{_W}tbl":
                rows = self.table(child)
                if rows:
                    out.append("\n".join(rows))
            elif child.tag == f"{_W}sdt":
                content = child.find(f"{_W}sdtContent")
                if content is not None:
                    out.extend(self.blocks(content))
            elif child.tag in (f"{_W}ins", f"{_W}moveTo", f"{_W}customXml"):
                out.extend(self.blocks(child))
        return out


def _read(z: zipfile.ZipFile, name: str) -> bytes | None:
    try:
        info = z.getinfo(name)
    except KeyError:
        return None
    if info.file_size > MAX_XML_BYTES:
        raise Unprocessable("This Word file is too large to open as a draft")
    return z.read(info)


def read_docx(data: bytes) -> Imported:
    """The text of a .docx in draft markup. Raises Unprocessable for anything that is not a usable Word file."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            document = _read(z, "word/document.xml")
            numbering_xml = _read(z, "word/numbering.xml")
            styles_xml = _read(z, "word/styles.xml")
            comments_xml = _read(z, "word/comments.xml")
    except zipfile.BadZipFile:
        raise Unprocessable("This is not a Word (.docx) file. Save it as .docx and try again.") from None
    if document is None:
        raise Unprocessable("This is not a Word (.docx) file. Save it as .docx and try again.")
    try:
        root = ET.fromstring(document)  # noqa: S314 - stdlib parser, as in vault.extract; size checked first
        reader = _Reader(_Numbering(numbering_xml), _Styles(styles_xml))
        body = root.find(f"{_W}body")
        blocks = reader.blocks(body) if body is not None else []
        comments = len(ET.fromstring(comments_xml).findall(f"{_W}comment")) if comments_xml else 0  # noqa: S314
    except ET.ParseError:
        raise Unprocessable(
            "This Word file could not be read. Open it in Word, save it again and retry."
        ) from None
    text = "\n\n".join(blocks)
    text = re.sub(r"[ \t]+\n", "\n", text).strip()
    if not text:
        raise Unprocessable("This Word file has no text to edit")
    if len(text) > MAX_CHARS:
        raise Unprocessable(
            f"This Word file is too long for a draft ({len(text):,} characters; the limit is 200,000)"
        )
    return Imported(text, reader.insertions, reader.deletions, comments)
