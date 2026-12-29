"""Optional email to the owner after a buy run or a failure. Totals and fund names only, never account details."""
from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage

from django.conf import settings

from .models import AuditEvent

SEND = None  # tests replace this with a function(message)


def send(subject: str, body: str) -> bool:
    if not (settings.SMTP_HOST and settings.SMTP_FROM and settings.SMTP_TO):
        return False
    msg = EmailMessage()
    msg["Subject"] = f"Spare Change: {subject}"[:120]
    msg["From"], msg["To"] = settings.SMTP_FROM, settings.SMTP_TO
    msg.set_content(body[:2000])
    try:
        if SEND is not None:
            SEND(msg)
        else:
            with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=20) as smtp:
                smtp.starttls(context=ssl.create_default_context())
                if settings.SMTP_USER:
                    smtp.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
                smtp.send_message(msg)
        return True
    except (OSError, smtplib.SMTPException):
        AuditEvent.objects.create(kind="email_failed")
        return False
