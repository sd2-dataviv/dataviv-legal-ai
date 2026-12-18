"""One-page terms summary of a contract, as Word (CTR-10): to send to a client or a colleague.

Standard library only, like the other .docx writers (ADR-011). A table of the terms with the words each was read
from, the open deadlines, and whether a person has checked the terms against the document.
"""

import io
import zipfile
from datetime import date
from xml.sax.saxutils import escape

from app.modules.assistant.docx import _CT, _RELS
from app.modules.contracts.schemas import ContractDetail

NAVY, MUTED, AMBER = "142640", "5E6878", "8A5300"
STATE = {
    "active": "Active",
    "expiring": "Ending soon",
    "expired": "Expired",
    "check_renewal": "Past its end date and renews automatically: check whether it was renewed",
    "terminated": "Terminated",
    "no_end_date": "No end date",
}
RENEWAL = {"auto": "Automatic", "option": "By agreement", "none": "No renewal"}
KIND = {
    "expiry": "Contract ends",
    "renewal_notice": "Last day to give notice",
    "payment": "Payment",
    "obligation": "Obligation",
    "hearing": "Hearing",
    "filing": "Filing",
    "reply": "Reply",
    "limitation": "Limitation",
    "other": "Other",
}


def _what(kind: str, title: str) -> str:
    """The deadline with its kind in front, unless its title already starts with it."""
    label = KIND.get(kind, "Other")
    return title if title.lower().startswith(label.lower()) else f"{label}: {title}"


def _day(d: date | None) -> str:
    return f"{d.day} {d:%B %Y}" if d else "Not stated"


def _run(
    text: str, *, bold: bool = False, size: int = 20, colour: str | None = None, italic: bool = False
) -> str:
    props = f'<w:sz w:val="{size}"/>' + ("<w:b/>" if bold else "") + ("<w:i/>" if italic else "")
    props += f'<w:color w:val="{colour}"/>' if colour else ""
    return f'<w:r><w:rPr>{props}</w:rPr><w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def _para(runs: str, *, after: int = 80) -> str:
    return f'<w:p><w:pPr><w:spacing w:before="0" w:after="{after}"/></w:pPr>{runs}</w:p>'


def _cell(content: str, width: int, *, shade: str | None = None) -> str:
    fill = f'<w:shd w:val="clear" w:color="auto" w:fill="{shade}"/>' if shade else ""
    return f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/>{fill}</w:tcPr>{content}</w:tc>'


def _table(widths: list[int], header: list[str], rows: list[list[str]]) -> str:
    border = '<w:{0} w:val="single" w:sz="4" w:space="0" w:color="D6DCD4"/>'
    borders = "".join(border.format(b) for b in ("top", "bottom", "insideH"))
    head = "".join(
        _cell(_para(_run(h, bold=True, size=18, colour="FFFFFF"), after=0), w, shade=NAVY)
        for h, w in zip(header, widths, strict=True)
    )
    body = "".join(
        "<w:tr>" + "".join(_cell(c, w) for c, w in zip(row, widths, strict=True)) + "</w:tr>" for row in rows
    )
    return (
        f'<w:tbl><w:tblPr><w:tblW w:w="{sum(widths)}" w:type="dxa"/><w:tblBorders>{borders}</w:tblBorders>'
        '<w:tblCellMar><w:top w:w="50" w:type="dxa"/><w:bottom w:w="50" w:type="dxa"/></w:tblCellMar></w:tblPr>'
        + "<w:tblGrid>"
        + "".join(f'<w:gridCol w:w="{w}"/>' for w in widths)
        + "</w:tblGrid>"
        + f"<w:tr><w:trPr><w:tblHeader/></w:trPr>{head}</w:tr>{body}</w:tbl>"
    )


def build_summary(c: ContractDetail, made_by: str, on: date) -> bytes:
    def source(key: str) -> str:
        e = c.evidence.get(key)
        if e is None:
            return _para(_run("No quote", size=16, colour=MUTED), after=0)
        if e.edited:
            return _para(_run("Entered by a person", size=16, colour=MUTED, italic=True), after=0)
        parts = []
        if e.quote:
            pages = f" (p. {e.page_from})" if e.page_from else ""
            parts.append(_run(f"“{e.quote}”{pages}", size=16, colour=MUTED))
        if e.flag or e.conflict:
            parts.append(_run(f"  Check: {e.conflict or e.flag}", size=16, colour=AMBER))
        return _para("".join(parts) or _run("No quote", size=16, colour=MUTED), after=0)

    notice = "Not stated"
    if c.notice_count and c.notice_unit:
        notice = f"{c.notice_count} {c.notice_unit}"
        if c.notice_deadline:
            notice += f"; give notice by {_day(c.notice_deadline)}"
    ends = _day(c.expiry_date)
    if c.expiry_date and c.days_left is not None and c.days_left >= 0:
        ends += f" ({c.days_left} days from {_day(on)})"
    terms = [
        ("Parties", c.parties or "Not stated", "parties"),
        ("Value", c.value or "Not stated", "value"),
        ("Starts", _day(c.effective_date), "effective_date"),
        ("Ends", ends, "expiry_date"),
        ("Term", c.term or "Not stated", "term"),
        ("Renewal", RENEWAL.get(c.renewal or "", "Not stated"), "renewal"),
        ("Notice period", notice, "notice"),
    ]
    if c.terminated_on:
        terms.append(("Terminated on", _day(c.terminated_on), ""))
    widths = [1900, 3100, 4026]
    rows = [
        [_para(_run(k, bold=True, size=18), after=0), _para(_run(v, size=18), after=0), source(key)]
        for k, v, key in terms
    ]
    checked = (
        f"Terms checked against the document by {c.confirmed_by.name} on {_day(c.confirmed_at.date())}."
        if c.confirmed_by and c.confirmed_at
        else "The terms were read by AI and have NOT been checked by a person yet. Check them against the contract."
    )
    body = [
        _para(_run(c.title, bold=True, size=32, colour=NAVY), after=40),
        _para(_run(f"{c.matter_title} · {STATE[c.state]}", size=18, colour=MUTED), after=160),
        _table(widths, ["Term", "What it says", "From the document"], rows),
        _para("", after=120),
    ]
    open_dates = [d for d in c.deadlines if d.status == "open"]
    if open_dates:
        body.append(_para(_run("Dates to act on", bold=True, size=22, colour=NAVY), after=60))
        body.append(
            _table(
                [1900, 4600, 2526],
                ["Date", "What", "Assigned to"],
                [
                    [
                        _para(_run(_day(d.due_date), size=18), after=0),
                        _para(_run(_what(d.kind, d.title), size=18), after=0),
                        _para(_run(d.assigned_to.name if d.assigned_to else "Nobody yet", size=18), after=0),
                    ]
                    for d in open_dates
                ],
            )
        )
        body.append(_para("", after=120))
    if c.notes:
        body.append(_para(_run("Notes", bold=True, size=22, colour=NAVY), after=60))
        body.extend(_para(_run(line, size=18)) for line in c.notes.splitlines() if line.strip())
    body.append(_para(_run(checked, size=16, colour=AMBER if not c.confirmed_by else MUTED), after=40))
    doc = f" Source document: {c.document_title}." if c.document_title else ""
    body.append(
        _para(_run(f"Prepared by {made_by} on {_day(on)} with Dataviv AI OS.{doc}", size=16, colour=MUTED))
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        + "".join(body)
        + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1200" w:right="1440" w:bottom="1200" w:left="1440" w:header="708" w:footer="708" w:gutter="0"/>'
        "</w:sectPr></w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CT)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("word/document.xml", xml)
    return buf.getvalue()
