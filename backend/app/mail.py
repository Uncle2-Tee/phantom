"""Email delivery. Backends: console (dev), smtp, resend, memory (tests).
Errors are classified so the outbox knows whether to retry: MailError(permanent=True) = give up."""
import asyncio
import logging
import smtplib
from email.message import EmailMessage

import httpx

from .config import get_settings

log = logging.getLogger("mail")
SENT: list[dict] = []  # memory backend (tests only)


class MailError(Exception):
    def __init__(self, msg: str, permanent: bool = False):
        super().__init__(msg)
        self.permanent = permanent


def _clean(s: str) -> str:
    return " ".join(s.split())  # no newlines in headers, ever


def _smtp_send(to: str, subject: str, text: str, html: str):
    s = get_settings()
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = _clean(s.mail_from), _clean(to), _clean(subject)
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    try:
        cls = smtplib.SMTP_SSL if s.smtp_ssl else smtplib.SMTP
        with cls(s.smtp_host, s.smtp_port, timeout=20) as c:
            if not s.smtp_ssl:
                c.starttls()
            if s.smtp_user:
                c.login(s.smtp_user, s.smtp_password)
            c.send_message(msg)
    except smtplib.SMTPRecipientsRefused:
        raise MailError("recipient refused", permanent=True)
    except smtplib.SMTPResponseException as e:
        raise MailError(f"smtp {e.smtp_code}", permanent=500 <= e.smtp_code < 600 and e.smtp_code not in (503, 530, 535))
    except (smtplib.SMTPException, OSError) as e:
        raise MailError(type(e).__name__)


async def _resend(to: str, subject: str, text: str, html: str):
    s = get_settings()
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.post("https://api.resend.com/emails", headers={"Authorization": f"Bearer {s.resend_api_key}"},
                             json={"from": s.mail_from, "to": [to], "subject": _clean(subject), "text": text, "html": html})
    except httpx.HTTPError as e:
        raise MailError(type(e).__name__)
    if r.status_code >= 400:
        raise MailError(f"resend {r.status_code}", permanent=r.status_code < 500 and r.status_code not in (408, 429))


async def send_email(to: str, subject: str, text: str, html: str) -> None:
    s = get_settings()
    if s.mail_backend == "memory":
        SENT.append({"to": to, "subject": subject, "text": text, "html": html})
    elif s.mail_backend == "console":
        if s.env == "dev":  # print, not log: the root logger drops INFO, and this is the dev's only "inbox"
            print(f"\n----- EMAIL to={to} subject={subject}\n{text}-----", flush=True)
        else:
            log.warning("MAIL_BACKEND=console outside dev: email to %s was NOT delivered", to)
    elif s.mail_backend == "smtp":
        await asyncio.to_thread(_smtp_send, to, subject, text, html)
    elif s.mail_backend == "resend":
        await _resend(to, subject, text, html)
    else:
        raise MailError("unknown MAIL_BACKEND", permanent=True)
