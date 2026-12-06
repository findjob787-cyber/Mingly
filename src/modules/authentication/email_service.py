"""
Email OTP sender - renders the branded templates/emails/otp.html and hands
it to the shared delivery channel (Resend / Brevo HTTPS APIs, SMTP fallback).

One template, four purposes: verify (signup), login, reset (forgot password)
and change (change password) - each with its own subject and headline.

If no provider is configured, or sending fails, the real error is logged and
the OTP is printed to the SERVER console (OTP_CONSOLE_FALLBACK=true).
"""
import logging

from src.config import get_settings
from src.core.exceptions import AppError
from src.modules.notifications.channels import render_email, send_email

settings = get_settings()
log = logging.getLogger("mingly.otp")

# purpose: (what the code is, headline, sentence under the headline)
_PURPOSE = {
    "verify": ("verification code", "Verify your email", "Use this code to finish creating your account."),
    "login": ("login code", "Your login code", "Use this code to log in to your account."),
    "reset": ("password reset code", "Reset your password", "Use this code to choose a new password for your account."),
    "change": ("password change code", "Confirm your new password", "Use this code to confirm the change to your password."),
}


async def send_otp_email(email: str, otp: str, ttl_seconds: int, purpose: str = "verify") -> bool:
    from src.modules.authentication.service import print_otp_to_console

    minutes = max(1, ttl_seconds // 60)
    what, headline, line = _PURPOSE.get(purpose, _PURPOSE["verify"])
    subject = f"{otp} is your {settings.app_name} {what}"
    text = (
        f"{headline}\n\nYour {settings.app_name} {what} is {otp}.\n"
        f"It expires in {minutes} minutes.\n\n"
        "If you didn't request this, you can ignore this email - nobody can use your account without this code."
    )
    html = render_email("otp.html", otp=otp, minutes=minutes, headline=headline, line=line, purpose=purpose)
    try:
        sent = await send_email(email, subject, text, html, raise_on_error=True)
    except Exception as exc:  # noqa: BLE001
        from src.modules.notifications.channels import _explain

        log.error("Email OTP send failed: %s", _explain(exc))
        print_otp_to_console("email", email, otp, f"Email send failed - {type(exc).__name__}: {exc}")
        if not settings.otp_console_fallback:
            raise AppError(503, "EMAIL_UNAVAILABLE", "We couldn't send the email right now. Please try again after some time.") from exc
        return False
    if not sent:
        print_otp_to_console("email", email, otp, "Email provider not configured")
    return bool(sent)
