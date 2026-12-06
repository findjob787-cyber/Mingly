"""
Outbound delivery channels: email (Resend HTTPS API, SMTP fallback) and SMS
(Twilio). All blocking network calls run in a worker thread.

Recipients are never printed in full to the console (masked), and message
bodies with personal data are never logged.
"""
import asyncio
import json
import logging
import re
import smtplib
import urllib.error
import urllib.request
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from src.config import get_settings

settings = get_settings()
log = logging.getLogger("mingly.channels")

TEMPLATES_DIR = Path(__file__).resolve().parents[3] / "templates" / "emails"
_env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)), autoescape=select_autoescape(["html"]))

RESEND_API_URL = "https://api.resend.com/emails"
BREVO_API_URL = "https://api.brevo.com/v3/smtp/email"
_E164 = re.compile(r"^\+[1-9]\d{7,14}$")


def mask_email(email: str) -> str:
    name, _, domain = email.partition("@")
    return f"{name[:2]}***@{domain}"


def mask_phone(phone: str) -> str:
    return f"{phone[:3]}*****{phone[-2:]}" if len(phone) > 6 else "***"


def render_email(template: str, **ctx) -> str:
    base = settings.public_base_url.rstrip("/")
    return _env.get_template(template).render(app_name=settings.app_name, base_url=base, **ctx)


# --------------------------------------------------------------------------
# Email
# --------------------------------------------------------------------------
def _send_resend(to: str, subject: str, text: str, html: str) -> None:
    payload = json.dumps(
        {"from": f"{settings.app_name} <{settings.resend_from_email}>", "to": [to], "subject": subject,
         "text": text, "html": html}
    ).encode()
    req = urllib.request.Request(
        RESEND_API_URL, data=payload, method="POST",
        headers={"Authorization": f"Bearer {settings.resend_api_key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        resp.read()


def _send_brevo(to: str, subject: str, text: str, html: str) -> None:
    """Brevo transactional email over HTTPS (port 443) - works on hosts that
    block SMTP ports. The sender address must be verified in Brevo
    (Senders & IP -> Senders); a Gmail address works, no domain needed."""
    sender = settings.brevo_from_email or settings.smtp_from_email
    payload = json.dumps({
        "sender": {"name": settings.app_name, "email": sender},
        "to": [{"email": to}],
        "subject": subject,
        "htmlContent": html,
        "textContent": text,
    }).encode()
    req = urllib.request.Request(
        BREVO_API_URL, data=payload, method="POST",
        headers={"api-key": settings.brevo_api_key, "Content-Type": "application/json", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        resp.read()


class _SMTPv4(smtplib.SMTP):
    """SMTP over IPv4 only: many containers have no IPv6 route, and trying
    the IPv6 address first fails with "[Errno 101] Network is unreachable"."""

    def _get_socket(self, host, port, timeout):
        import socket

        infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
        last: OSError | None = None
        for family, socktype, proto, _, addr in infos:
            sock = socket.socket(family, socktype, proto)
            sock.settimeout(timeout)
            try:
                sock.connect(addr)
                return sock
            except OSError as exc:
                last = exc
                sock.close()
        raise last or OSError(f"cannot resolve {host}")


def _send_smtp(to: str, subject: str, text: str, html: str) -> None:
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = formataddr((settings.app_name, settings.smtp_from_email))
    msg["To"] = to
    msg.attach(MIMEText(text, "plain", "utf-8"))
    msg.attach(MIMEText(html, "html", "utf-8"))
    if settings.smtp_port == 465:
        with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=15) as server:
            server.login(settings.smtp_username, settings.smtp_password)
            server.sendmail(settings.smtp_from_email, [to], msg.as_string())
    else:
        with _SMTPv4(settings.smtp_host, settings.smtp_port, timeout=15) as server:
            server.ehlo()
            if settings.smtp_use_tls:
                server.starttls()
                server.ehlo()
            server.login(settings.smtp_username, settings.smtp_password)
            server.sendmail(settings.smtp_from_email, [to], msg.as_string())


def _smtp_configured() -> bool:
    return bool(settings.smtp_host and settings.smtp_username and settings.smtp_password)


def log_email_setup() -> None:
    """One line at startup so a missing/blocked provider is obvious in the log."""
    providers = []
    if settings.resend_api_key:
        providers.append(f"Resend (from {settings.resend_from_email})")
    if settings.brevo_api_key:
        providers.append(f"Brevo (from {settings.brevo_from_email or settings.smtp_from_email})")
    if _smtp_configured():
        providers.append(f"SMTP {settings.smtp_host}:{settings.smtp_port}")
    if providers:
        log.info("Email delivery: %s", " -> ".join(providers))
    else:
        log.error("Email delivery: NOT CONFIGURED - set BREVO_API_KEY (or RESEND_API_KEY / SMTP_USERNAME+SMTP_PASSWORD)")


def _explain(exc: Exception) -> str:
    """A short, actionable reason for the server log (never the message body)."""
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return "SMTP login rejected - for Gmail use a 16-character App Password, not the account password"
    if isinstance(exc, urllib.error.HTTPError):
        try:
            detail = exc.read().decode()[:200]
        except Exception:  # noqa: BLE001
            detail = ""
        provider = "Brevo" if "brevo" in (exc.url or "") else "Resend"
        hint = ""
        if exc.code in (400, 401, 403) and provider == "Brevo":
            hint = " (check BREVO_API_KEY and that the sender email is verified in Brevo -> Senders)"
        elif exc.code == 403:
            hint = " (onboarding@resend.dev can only send to your own Resend account email - verify a domain)"
        return f"{provider} HTTP {exc.code}{hint} {detail}"
    if isinstance(exc, (TimeoutError, OSError)) and not isinstance(exc, smtplib.SMTPException):
        return (f"{type(exc).__name__}: {exc} - cannot reach {settings.smtp_host}:{settings.smtp_port}. "
                "This host blocks outgoing SMTP (Render's free plan does); set BREVO_API_KEY to send over HTTPS")
    return f"{type(exc).__name__}: {str(exc)[:200]}"


async def send_email(to: str, subject: str, text: str, html: str, *, raise_on_error: bool = False) -> bool:
    """Returns True if handed to a provider. Tries Resend, Brevo, then SMTP. Never
    leaks provider errors upward unless raise_on_error (OTP emails must fail
    loudly so the user can retry)."""
    if not to:
        return False
    attempts = []
    if settings.resend_api_key:
        attempts.append(("resend", _send_resend))
    if settings.brevo_api_key:
        attempts.append(("brevo", _send_brevo))
    if _smtp_configured():
        attempts.append(("smtp", _send_smtp))
    if not attempts:
        if settings.app_env == "development":
            print(f"[DEV] Email not configured — would send '{subject}' to {mask_email(to)}")
            return False
        log.error("Email to %s not sent: no email provider configured", mask_email(to))
        if raise_on_error:
            raise RuntimeError("No email provider configured.")
        return False

    last_exc: Exception | None = None
    for name, sender in attempts:
        try:
            await asyncio.to_thread(sender, to, subject, text, html)
            return True
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            log.error("Email via %s to %s failed: %s", name, mask_email(to), _explain(exc))
    if raise_on_error and last_exc is not None:
        raise last_exc
    return False


# --------------------------------------------------------------------------
# SMS
# --------------------------------------------------------------------------
def _twilio_configured() -> bool:
    return bool(settings.twilio_account_sid and settings.twilio_auth_token and settings.twilio_from_number)


async def send_sms(phone: str, body: str, *, raise_on_error: bool = False) -> bool:
    if not _twilio_configured() or not _E164.match(phone):
        if settings.app_env == "development":
            print(f"[DEV] SMS not sent (not configured / invalid number) to {mask_phone(phone)}")
            return False
        if raise_on_error:
            raise RuntimeError("SMS provider not configured.")
        return False

    from twilio.rest import Client

    def _send() -> None:
        Client(settings.twilio_account_sid, settings.twilio_auth_token).messages.create(
            to=phone, from_=settings.twilio_from_number, body=body
        )

    try:
        await asyncio.to_thread(_send)
        return True
    except Exception as exc:  # noqa: BLE001
        log.error("SMS send failed to %s: %s", mask_phone(phone), type(exc).__name__)
        if raise_on_error:
            raise
        return False
