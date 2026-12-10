"""iCalendar export (RFC 5545), so Outlook, Google Calendar or a phone does the reminding (CTR-07)."""

from datetime import UTC, datetime, timedelta

from app.modules.contracts.schemas import DeadlineOut


def _escape(s: str) -> str:
    s = s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return s.replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n")


def _fold(line: str) -> str:
    """At most 75 octets a line, never splitting a UTF-8 character (Hindi titles)."""
    out: list[str] = []
    current, size = "", 0
    for ch in line:
        n = len(ch.encode())
        if size + n > 75:
            out.append(current)
            current, size = " ", 1
        current += ch
        size += n
    return "\r\n".join([*out, current])


def build_ics(deadlines: list[DeadlineOut]) -> bytes:
    stamp = f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Dataviv//AI OS deadlines//EN", "CALSCALE:GREGORIAN"]
    for d in deadlines:
        about = [f"Matter: {d.matter_title}"]
        if d.document_title:
            about.append(f"Document: {d.document_title}" + (f", p. {d.page_from}" if d.page_from else ""))
        if d.assigned_to:
            about.append(f"Assigned to: {d.assigned_to.name}")
        if d.confirmed_by is None:
            about.append("Not checked yet: confirm this date against the document.")
        if d.notes:
            about.append(d.notes)
        title = d.title if d.confirmed_by else f"[To check] {d.title}"
        lines += [
            "BEGIN:VEVENT",
            f"UID:{d.id}@dataviv-ai-os",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{d.due_date:%Y%m%d}",
            f"DTEND;VALUE=DATE:{d.due_date + timedelta(days=1):%Y%m%d}",
            f"SUMMARY:{_escape(title)}",
            f"DESCRIPTION:{_escape(chr(10).join(about))}",
            "TRANSP:TRANSPARENT",
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            f"DESCRIPTION:{_escape(title)}",
            f"TRIGGER:-P{d.remind_days}D" if d.remind_days else "TRIGGER:PT0S",
            "END:VALARM",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return ("\r\n".join(_fold(x) for x in lines) + "\r\n").encode()
