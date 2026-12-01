"""Outgoing mail (MAIL_TYPE = smtp, resend or sendgrid; unset = mail is not sent).

Messages are rendered from this backend's own templates (templates/mail/<name>.txt, with an
optional .<language>.txt variant). Sending runs in Celery tasks (apps.accounts.tasks)."""

import logging
import smtplib
import ssl
from email.message import EmailMessage, Message
from email.mime.text import MIMEText

import httpx
from django.conf import settings
from django.template import Context
from django.template.loader import select_template

logger = logging.getLogger(__name__)


def is_configured() -> bool:
    return bool(settings.MAIL_TYPE)


def render(template: str, language: str | None, context: dict) -> tuple[str, str]:
    """(subject, body) from templates/mail/<template>[.<language>].txt; first line is the subject."""
    names = [f"mail/{template}.{language}.txt"] if language else []
    names.append(f"mail/{template}.txt")
    # Plain-text mail: no HTML escaping of names ("Admin's Workspace" stays as written).
    text = select_template(names).template.render(Context(context, autoescape=False))
    subject, _, body = text.partition("\n")
    return subject.strip(), body.lstrip("\n")


def send(to: str, subject: str, body: str, html: str | None = None):
    """Send one message: plain text, or HTML only when `html` is given (human-input form mail)."""
    if not is_configured():
        logger.warning("mail is not configured (MAIL_TYPE unset); not sending '%s' to %s", subject, to)
        return
    sender = settings.MAIL_DEFAULT_SEND_FROM or ""
    if settings.MAIL_TYPE == "smtp":
        host, port = settings.SMTP_SERVER or "", settings.SMTP_PORT or 465
        message: Message
        if html is not None:  # an HTML part as given (EmailMessage would end it with a newline)
            message = MIMEText(html, "html", "utf-8")
        else:
            message = EmailMessage()
            message.set_content(body)
        message["From"], message["To"], message["Subject"] = sender, to, subject
        if settings.SMTP_USE_TLS and not settings.SMTP_OPPORTUNISTIC_TLS:
            server: smtplib.SMTP = smtplib.SMTP_SSL(
                host,
                port,
                local_hostname=settings.SMTP_LOCAL_HOSTNAME,
                context=ssl.create_default_context(),
                timeout=10,
            )
        else:
            server = smtplib.SMTP(host, port, local_hostname=settings.SMTP_LOCAL_HOSTNAME, timeout=10)
            if settings.SMTP_USE_TLS and settings.SMTP_OPPORTUNISTIC_TLS:
                server.starttls(context=ssl.create_default_context())
        with server:
            if settings.SMTP_USERNAME:
                server.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD or "")
            server.send_message(message)
    elif settings.MAIL_TYPE == "resend":
        url = (settings.RESEND_API_URL or "https://api.resend.com").rstrip("/") + "/emails"
        resp = httpx.post(
            url,
            headers={"Authorization": f"Bearer {settings.RESEND_API_KEY}"},
            json={"from": sender, "to": [to], "subject": subject, **({"html": html} if html is not None else {"text": body})},
            timeout=10,
        )
        resp.raise_for_status()
    elif settings.MAIL_TYPE == "sendgrid":
        resp = httpx.post(
            "https://api.sendgrid.com/v3/mail/send",
            headers={"Authorization": f"Bearer {settings.SENDGRID_API_KEY}"},
            json={
                "personalizations": [{"to": [{"email": to}]}],
                "from": {"email": sender},
                "subject": subject,
                "content": [{"type": "text/html", "value": html} if html is not None else {"type": "text/plain", "value": body}],
            },
            timeout=10,
        )
        resp.raise_for_status()
    else:
        raise ValueError(f"MAIL_TYPE={settings.MAIL_TYPE} is not supported")
