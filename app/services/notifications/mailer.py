"""Transactional email.

Three outcomes are possible and they are kept strictly apart, because
conflating them is what makes a broken mail setup look like a working one:

* ``SENT``       — the SMTP server accepted the message.
* ``SUPPRESSED`` — no delivery was attempted, on purpose: either SMTP is not
  configured or ``MAIL_SUPPRESS_SEND`` is on. The fully rendered message is
  written to the application log so development still works offline.
* ``FAILED``     — delivery was attempted and the server refused it. The real
  SMTP exception plus a plain-language cause is logged.

``Mailer.diagnose()`` produces the structured report behind ``flask mail-test``,
``flask doctor`` and the developer panel on the forgot-password page.
"""

from __future__ import annotations

import re
import smtplib
import socket
import ssl
from dataclasses import dataclass, field
from email.utils import parseaddr
from enum import Enum
from typing import Any

from flask import current_app, render_template, url_for
from flask_mail import Message

from app.extensions import mail

#: Google App Passwords are exactly sixteen lower-case letters, shown to the
#: user as four groups of four. Anything else in MAIL_PASSWORD against a Gmail
#: server is almost certainly the account password, which Gmail always rejects.
APP_PASSWORD_LENGTH = 16
APP_PASSWORD_PATTERN = re.compile(r"^[A-Za-z0-9]{16}$")

APP_PASSWORD_URL = "https://myaccount.google.com/apppasswords"


class MailOutcome(Enum):
    """What actually happened to a message."""

    SENT = "sent"
    SUPPRESSED = "suppressed"
    FAILED = "failed"

    def __bool__(self) -> bool:
        # Callers written against the older bool-returning API keep working:
        # only a genuine delivery is truthy.
        return self is MailOutcome.SENT


def _sender_address(raw: str) -> str:
    """Return the bare address from a `Name <addr@host>` sender string."""
    return (parseaddr(raw or "")[1] or "").strip()


@dataclass(frozen=True)
class MailDiagnosis:
    """A structured, printable verdict on the current MAIL_* configuration."""

    status: str  # "ready" | "suppressed" | "incomplete"
    server: str
    port: int
    use_tls: bool
    use_ssl: bool
    username: str
    sender: str
    password_present: bool
    password_length: int
    password_is_app_password_shape: bool
    suppress_send: bool
    is_gmail: bool
    missing: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    next_action: str = ""

    @property
    def ok(self) -> bool:
        """True when a delivery attempt will actually be made."""
        return self.status == "ready"

    def summary(self) -> str:
        """One sentence suitable for a flash message or a log line."""
        if self.status == "incomplete":
            return f"Email is not configured ({', '.join(self.missing)} not set)."
        if self.status == "suppressed":
            return "Email is configured but MAIL_SUPPRESS_SEND is on, so nothing is delivered."
        if self.warnings:
            return "Email is configured, but " + self.warnings[0]
        return f"Email is configured to send through {self.server}:{self.port} as {self.username}."

    def settings(self) -> dict[str, str]:
        """The MAIL_* values as they will be used, with the password masked."""
        if not self.password_present:
            password = "(not set)"
        else:
            password = f"{'*' * self.password_length} ({self.password_length} characters)"
        return {
            "MAIL_SERVER": self.server or "(not set)",
            "MAIL_PORT": str(self.port),
            "MAIL_USE_TLS": "true" if self.use_tls else "false",
            "MAIL_USE_SSL": "true" if self.use_ssl else "false",
            "MAIL_USERNAME": self.username or "(not set)",
            "MAIL_PASSWORD": password,
            "MAIL_DEFAULT_SENDER": self.sender or "(not set)",
            "MAIL_SUPPRESS_SEND": "true" if self.suppress_send else "false",
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "ok": self.ok,
            "settings": self.settings(),
            "missing": list(self.missing),
            "problems": list(self.problems),
            "warnings": list(self.warnings),
            "next_action": self.next_action,
            "summary": self.summary(),
        }

    def as_lines(self) -> list[str]:
        """A human-readable block for the console."""
        lines = [f"Status: {self.status.upper()} — {self.summary()}", ""]
        for key, value in self.settings().items():
            lines.append(f"  {key:<22} {value}")
        if self.problems:
            lines.append("")
            lines.append("Problems:")
            lines.extend(f"  - {problem}" for problem in self.problems)
        if self.warnings:
            lines.append("")
            lines.append("Warnings:")
            lines.extend(f"  - {warning}" for warning in self.warnings)
        lines.append("")
        lines.append(f"Next action: {self.next_action}")
        return lines


def explain_smtp_error(exc: BaseException) -> str:
    """Translate an SMTP/socket exception into an action the user can take."""
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        code = getattr(exc, "smtp_code", 0)
        if code in (534, 535):
            return (
                "The server rejected your username/password. On Gmail this nearly always means "
                "MAIL_PASSWORD is your normal Google password instead of a 16-character App "
                f"Password. Turn on 2-Step Verification, then create one at {APP_PASSWORD_URL} "
                "and paste it into .env with no spaces."
            )
        return "The server rejected the credentials. Check MAIL_USERNAME and MAIL_PASSWORD."
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return (
            "The server refused the From address. Gmail only accepts mail from the account you "
            "authenticated as, so set MAIL_DEFAULT_SENDER to that same address (a display name "
            "in front of it is fine)."
        )
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return "The server refused the recipient address. Check it for typos."
    if isinstance(exc, smtplib.SMTPNotSupportedError):
        return (
            "The server does not support what was asked of it — usually STARTTLS. Check "
            "MAIL_PORT/MAIL_USE_TLS: 587 needs MAIL_USE_TLS=true, 465 needs MAIL_USE_SSL=true."
        )
    if isinstance(exc, smtplib.SMTPServerDisconnected):
        return (
            "The server closed the connection unexpectedly. This is typical of an SSL/TLS "
            "mismatch: port 587 must use MAIL_USE_TLS=true, port 465 must use MAIL_USE_SSL=true."
        )
    if isinstance(exc, ssl.SSLError):
        return (
            "The TLS handshake failed. You are probably speaking SSL to a STARTTLS port (or the "
            "reverse). Use 587 + MAIL_USE_TLS=true, or 465 + MAIL_USE_SSL=true."
        )
    if isinstance(exc, socket.gaierror):
        return (
            "The mail server name could not be resolved. Check MAIL_SERVER for typos and check "
            "that this machine has working DNS/internet."
        )
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return (
            "The connection timed out. A firewall, campus network or ISP is very likely blocking "
            "outbound port 587. Try a mobile hotspot, or use port 465 with MAIL_USE_SSL=true."
        )
    if isinstance(exc, ConnectionRefusedError):
        return (
            "The connection was refused. Nothing is listening on that host and port — check "
            "MAIL_SERVER and MAIL_PORT."
        )
    if isinstance(exc, OSError):
        return (
            "The network connection to the mail server failed. Check your internet connection "
            "and whether outbound SMTP is blocked here."
        )
    return "Unexpected failure while sending. The exception text above is the authoritative clue."


@dataclass(frozen=True)
class MailAttempt:
    """The result of a deliberate test delivery, for the CLI to print."""

    outcome: MailOutcome
    diagnosis: MailDiagnosis
    error: str | None = None
    cause: str | None = None


class Mailer:
    # -- diagnosis ---------------------------------------------------------
    def diagnose(self) -> MailDiagnosis:
        """Inspect the live configuration and say exactly what is wrong."""
        cfg = current_app.config
        server = (cfg.get("MAIL_SERVER") or "").strip()
        port = int(cfg.get("MAIL_PORT") or 0)
        use_tls = bool(cfg.get("MAIL_USE_TLS"))
        use_ssl = bool(cfg.get("MAIL_USE_SSL"))
        username = (cfg.get("MAIL_USERNAME") or "").strip()
        # The password is stripped in config.py, but a value injected directly
        # into app.config (tests, hosting panels) may not have been.
        password = (cfg.get("MAIL_PASSWORD") or "").strip()
        sender_raw = (cfg.get("MAIL_DEFAULT_SENDER") or "").strip()
        suppress = bool(cfg.get("MAIL_SUPPRESS_SEND", True))
        is_gmail = server.lower().endswith(("gmail.com", "googlemail.com"))

        missing = [
            name
            for name, value in (
                ("MAIL_SERVER", server),
                ("MAIL_USERNAME", username),
                ("MAIL_PASSWORD", password),
                ("MAIL_DEFAULT_SENDER", sender_raw),
            )
            if not value
        ]
        if not port:
            missing.append("MAIL_PORT")

        app_password_shape = bool(APP_PASSWORD_PATTERN.match(password))
        problems: list[str] = []
        warnings: list[str] = []

        for name in missing:
            problems.append(f"{name} is empty in your .env file.")
        if suppress:
            problems.append(
                "MAIL_SUPPRESS_SEND is true, so messages are written to the log instead of "
                "being delivered."
            )

        # Shape checks: these do not stop a send attempt, but they predict the
        # failure the user is about to see.
        if password and is_gmail and not app_password_shape:
            warnings.append(
                f"MAIL_PASSWORD is {len(password)} characters. A Google App Password is exactly "
                f"{APP_PASSWORD_LENGTH} letters and digits with no spaces — Gmail rejects normal "
                "account passwords with '535 Username and Password not accepted'."
            )
        if use_tls and use_ssl:
            warnings.append(
                "MAIL_USE_TLS and MAIL_USE_SSL are both true. Enable exactly one: TLS for port "
                "587, SSL for port 465."
            )
        elif port == 587 and not use_tls:
            warnings.append("Port 587 requires MAIL_USE_TLS=true.")
        elif port == 465 and not use_ssl:
            warnings.append("Port 465 requires MAIL_USE_SSL=true.")

        sender = _sender_address(sender_raw)
        if sender_raw and not sender:
            warnings.append(
                f"MAIL_DEFAULT_SENDER ({sender_raw}) does not contain a valid email address. "
                "Use either 'you@gmail.com' or 'ZamPredict <you@gmail.com>'."
            )
        elif is_gmail and username and sender and sender.lower() != username.lower():
            warnings.append(
                f"MAIL_DEFAULT_SENDER sends as {sender} but you authenticate as {username}. "
                "Gmail refuses that unless the address is a verified alias — set them to the "
                "same address."
            )

        if missing:
            status = "incomplete"
        elif suppress:
            status = "suppressed"
        else:
            status = "ready"

        return MailDiagnosis(
            status=status,
            server=server,
            port=port,
            use_tls=use_tls,
            use_ssl=use_ssl,
            username=username,
            sender=sender_raw,
            password_present=bool(password),
            password_length=len(password),
            password_is_app_password_shape=app_password_shape,
            suppress_send=suppress,
            is_gmail=is_gmail,
            missing=missing,
            problems=problems,
            warnings=warnings,
            next_action=self._next_action(
                status=status,
                missing=missing,
                suppress=suppress,
                is_gmail=is_gmail,
                password=password,
                app_password_shape=app_password_shape,
                warnings=warnings,
            ),
        )

    @staticmethod
    def _next_action(
        *,
        status: str,
        missing: list[str],
        suppress: bool,
        is_gmail: bool,
        password: str,
        app_password_shape: bool,
        warnings: list[str],
    ) -> str:
        """The single most useful thing to do next, in priority order."""
        if "MAIL_USERNAME" in missing or "MAIL_PASSWORD" in missing:
            if is_gmail:
                return (
                    "Open .env and set MAIL_USERNAME to your full Gmail address and MAIL_PASSWORD "
                    f"to a 16-character App Password from {APP_PASSWORD_URL} (turn on 2-Step "
                    "Verification first, or the page will not appear). See docs/EMAIL_SETUP.md."
                )
            return (
                "Open .env and set MAIL_USERNAME and MAIL_PASSWORD for your SMTP provider. "
                "See docs/EMAIL_SETUP.md."
            )
        if missing:
            return f"Open .env and set {', '.join(missing)}. See docs/EMAIL_SETUP.md."
        if suppress:
            return (
                "Set MAIL_SUPPRESS_SEND=false in .env and restart the server. Until you do, every "
                "message is only written to var/logs — the app will still report success."
            )
        if is_gmail and password and not app_password_shape:
            return (
                "Replace MAIL_PASSWORD with a 16-character App Password from "
                f"{APP_PASSWORD_URL}, pasted without spaces, then run: flask mail-test --to "
                "your.address@gmail.com"
            )
        if warnings:
            return (
                "Resolve the warning above, then confirm with: flask mail-test --to "
                "your.address@example.com"
            )
        return (
            "Configuration looks correct. Confirm delivery with: flask mail-test --to "
            "your.address@example.com"
        )

    # -- sending -----------------------------------------------------------
    def send(
        self, subject: str, recipients: list[str], *, template: str, **context: Any
    ) -> MailOutcome:
        """Render `template` (.html + .txt) and deliver it. Never raises."""
        html = render_template(f"emails/{template}.html", subject=subject, **context)
        text = render_template(f"emails/{template}.txt", subject=subject, **context)
        to = ", ".join(recipients)

        diagnosis = self.diagnose()
        if not diagnosis.ok:
            # Not an error: development is expected to run without SMTP. Log
            # the whole message so the link inside it is still usable, and log
            # *why* nothing was sent so this is never mistaken for a delivery.
            current_app.logger.info(
                "[mail %s] to=%s subject=%s — %s Next: %s\n%s",
                diagnosis.status,
                to,
                subject,
                diagnosis.summary(),
                diagnosis.next_action,
                text,
            )
            return MailOutcome.SUPPRESSED

        message = Message(subject=subject, recipients=recipients, body=text, html=html)
        try:
            mail.send(message)
        except Exception as exc:  # noqa: BLE001 - transactional mail must not break a request
            current_app.logger.error(
                "Email delivery to %s failed (%s): %s | Likely cause: %s",
                to,
                type(exc).__name__,
                exc,
                explain_smtp_error(exc),
            )
            return MailOutcome.FAILED
        current_app.logger.info("Sent '%s' to %s", subject, to)
        return MailOutcome.SENT

    def send_test(self, recipient: str) -> MailAttempt:
        """Deliver a diagnostic message and report precisely what happened.

        This deliberately drives smtplib directly rather than going through
        Flask-Mail. Flask-Mail snapshots MAIL_SUPPRESS_SEND at init_app() time
        and then silently discards messages, which is exactly the behaviour a
        person running `flask mail-test` is trying to see through. Talking to
        the server ourselves also hands us the unwrapped SMTP exception.
        """
        diagnosis = self.diagnose()
        if diagnosis.missing:
            return MailAttempt(
                outcome=MailOutcome.SUPPRESSED,
                diagnosis=diagnosis,
                cause="Nothing was attempted: the configuration is incomplete.",
            )

        cfg = current_app.config
        subject = f"{cfg.get('APP_NAME', 'ZamPredict')} test message"
        body = (
            "This is a test message from ZamPredict.\n\n"
            f"It was sent through {diagnosis.server}:{diagnosis.port} as {diagnosis.username}.\n"
            "If you are reading it in your inbox, password reset emails and alert digests "
            "will now be delivered too.\n"
        )
        message = Message(
            subject=subject,
            recipients=[recipient],
            body=body,
            sender=cfg.get("MAIL_DEFAULT_SENDER"),
        )

        try:
            self._smtp_deliver(message, diagnosis)
        except Exception as exc:  # noqa: BLE001 - the CLI prints, it does not crash
            current_app.logger.error(
                "Test email to %s failed (%s): %s", recipient, type(exc).__name__, exc
            )
            return MailAttempt(
                outcome=MailOutcome.FAILED,
                diagnosis=diagnosis,
                error=f"{type(exc).__name__}: {exc}",
                cause=explain_smtp_error(exc),
            )
        current_app.logger.info("Test email delivered to %s", recipient)
        return MailAttempt(outcome=MailOutcome.SENT, diagnosis=diagnosis)

    @staticmethod
    def _smtp_deliver(message: Message, diagnosis: MailDiagnosis, timeout: int = 20) -> None:
        """Open a real SMTP session and hand over one message.

        Mirrors Flask-Mail's own connection setup so a success here means a
        success for ordinary application mail as well.
        """
        client: smtplib.SMTP
        if diagnosis.use_ssl:
            client = smtplib.SMTP_SSL(diagnosis.server, diagnosis.port, timeout=timeout)
        else:
            client = smtplib.SMTP(diagnosis.server, diagnosis.port, timeout=timeout)
        try:
            client.ehlo()
            if diagnosis.use_tls:
                client.starttls(context=ssl.create_default_context())
                client.ehlo()
            client.login(diagnosis.username, current_app.config.get("MAIL_PASSWORD") or "")
            client.sendmail(
                _sender_address(diagnosis.sender) or diagnosis.username,
                list(message.send_to),
                message.as_bytes(),
            )
        finally:
            try:
                client.quit()
            except Exception:  # noqa: BLE001 - a failed QUIT must not mask the real error
                client.close()

    # -- concrete messages -------------------------------------------------
    def send_verification(self, user, token: str) -> MailOutcome:
        link = url_for("auth.verify_email", token=token, _external=True)
        return self.send(
            "Confirm your ZamPredict email address",
            [user.email],
            template="verify_email",
            user=user,
            link=link,
        )

    def send_password_reset(self, user, token: str) -> MailOutcome:
        link = url_for("auth.reset_password", token=token, _external=True)
        return self.send(
            "Reset your ZamPredict password",
            [user.email],
            template="reset_password",
            user=user,
            link=link,
            ttl_minutes=current_app.config["PASSWORD_RESET_TTL_MINUTES"],
        )

    def send_alert_digest(self, user, business, alerts: list) -> MailOutcome:
        if not user.notify_email or not user.notify_alerts or not alerts:
            return MailOutcome.SUPPRESSED

        # Email delivery is a paid capability. Transactional mail — password
        # resets, address verification — is never gated; only the optional
        # digests a free account has not paid for.
        from app.services.billing import entitlements_for

        if not entitlements_for(user).can("email_notifications"):
            return MailOutcome.SUPPRESSED
        return self.send(
            f"{len(alerts)} new insight(s) for {business.display_name}",
            [user.email],
            template="alert_digest",
            user=user,
            business=business,
            alerts=alerts,
            link=url_for("alerts.index", _external=True),
        )
