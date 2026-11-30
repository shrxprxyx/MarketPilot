"""Outgoing email (FR-AUTH-06). With no SMTP host configured the message is written to the log
instead, so development and demos work without a mail provider."""
import asyncio
import logging
import smtplib
from email.message import EmailMessage

from app.config import settings

logger = logging.getLogger(__name__)


def _send_smtp(msg: EmailMessage) -> None:
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
        smtp.starttls()
        if settings.smtp_user:
            smtp.login(settings.smtp_user, settings.smtp_password)
        smtp.send_message(msg)


async def send_email(to: str, subject: str, body: str) -> None:
    """Never raises: a mail outage must not change what the caller tells the user."""
    if not settings.smtp_host:
        logger.info("Email to %s (no SMTP configured)\nSubject: %s\n%s", to, subject, body)
        return
    msg = EmailMessage()
    msg["From"] = settings.smtp_from
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    try:
        await asyncio.to_thread(_send_smtp, msg)
    except Exception:
        logger.warning("Could not send email to %s", to, exc_info=True)
