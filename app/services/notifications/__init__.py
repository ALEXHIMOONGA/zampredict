"""Outbound notification channels."""

from app.services.notifications.mailer import (
    MailAttempt,
    MailDiagnosis,
    Mailer,
    MailOutcome,
    explain_smtp_error,
)

__all__ = [
    "MailAttempt",
    "MailDiagnosis",
    "MailOutcome",
    "Mailer",
    "explain_smtp_error",
]
