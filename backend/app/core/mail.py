"""Outgoing e-mail (Step 10): reminder digests. Standard library smtplib, run in a thread.

The fake backend keeps messages in OUTBOX for tests and keyless dev. No message body is ever logged."""

import asyncio
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage

from app.core.config import get_settings


@dataclass(frozen=True)
class Mail:
    to: str
    subject: str
    text: str
    html: str


OUTBOX: list[Mail] = []


class MailError(Exception):
    """Sending failed. The text is safe to store: it never contains the password."""


def enabled() -> bool:
    s = get_settings()
    if s.mail_backend == "fake":
        return True
    return s.mail_backend in ("smtp", "auto") and bool(s.smtp_host and s.smtp_from)


def _send_smtp(m: Mail) -> None:
    s = get_settings()
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = s.smtp_from, m.to, m.subject
    msg.set_content(m.text)
    msg.add_alternative(m.html, subtype="html")
    context = ssl.create_default_context()
    try:
        if s.smtp_security == "ssl":
            server: smtplib.SMTP = smtplib.SMTP_SSL(
                s.smtp_host or "", s.smtp_port, context=context, timeout=30
            )
        else:
            server = smtplib.SMTP(s.smtp_host or "", s.smtp_port, timeout=30)
        with server:
            if s.smtp_security == "starttls":
                server.starttls(context=context)
            if s.smtp_username and s.smtp_password:
                server.login(s.smtp_username, s.smtp_password.get_secret_value())
            server.send_message(msg)
    except (OSError, smtplib.SMTPException) as e:
        raise MailError(f"{type(e).__name__}: {str(e)[:200]}") from None


async def send(m: Mail) -> None:
    if get_settings().mail_backend == "fake":
        OUTBOX.append(m)
        return
    await asyncio.to_thread(_send_smtp, m)
