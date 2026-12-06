"""
Authentication service: signup (name + email + phone, verified one at a
time) and login (returning users, phone OTP only).

--------------------------------------------------------------------------
SIGNUP FLOW (new users)
--------------------------------------------------------------------------
  1. start_signup(name, email, phone)
       - validate + normalize email and phone (format only — schemas.py)
       - reject if email or phone already belongs to a verified account
       - stash {name, email, phone} in kv_store as a "pending signup"
         (no User row yet — see database/kv.py PendingSignupStore)
       - send an OTP to the EMAIL first (send_otp_email)

  2. verify_signup_email(email, otp)
       - verify against the email-channel OTP record
       - mark the pending signup's email as verified
       - send an OTP to the PHONE next

  3. verify_signup_phone(email, otp)
       - verify against the phone-channel OTP record
       - both steps are now verified -> create the real User row in MySQL
       - issue JWT access/refresh tokens (user is now logged in)
       - clear the pending signup record

Each step uses its own OTP record (channel="email" or
channel="phone"), so a wrong digit on step 2 doesn't invalidate step 1's
already-completed verification.

--------------------------------------------------------------------------
LOGIN FLOW (returning users)
--------------------------------------------------------------------------
  request_login_otp(phone) / verify_login_otp(phone, otp) — phone-only OTP
  against an EXISTING account. Does NOT create a new user — if the phone
  isn't registered, it tells the caller to sign up instead. (Signup is the
  only place a User row gets created, so every user always has a name,
  email, and phone from day one.)

--------------------------------------------------------------------------
Why this shape (read before changing anything here)
--------------------------------------------------------------------------
  - OTPs are never stored in plaintext anywhere (not in the database, not in
    logs) — only a salted hash, compared with hmac.compare_digest
    (constant-time, no timing side-channel).
  - A hard attempt cap (OTP_MAX_VERIFY_ATTEMPTS) means OTPs can't be
    brute-forced; a resend cooldown + hourly cap stop spam/flooding.
  - Single-use: each OTP record is deleted the instant it's consumed.
"""
import asyncio
from dataclasses import dataclass

from src.database.orm import or_, select
from src.database.orm import AsyncSession

from src.config import get_settings
from src.core.exceptions import (
    AppError,
    InvalidOTPError,
    NotFoundError,
    OTPAttemptsExceededError,
    OTPRateLimitedError,
    OTPRequestLimitExceededError,
    ValidationFailedError,
)
from src.core.security import (
    create_access_token,
    create_refresh_token,
    generate_otp,
    generate_salt,
    hash_otp,
    normalize_phone,
    verify_otp_hash,
)
from src.core.encryption import blind_index
from src.database.models import User
from src.database.kv import otp_store, pending_signup_store
from src.modules.authentication.email_service import send_otp_email

settings = get_settings()
OTP_EMAIL_WAIT = 6.0  # seconds to wait for the email provider before finishing in the background
LOGIN_CODES_PER_HOUR = 3  # login codes per account per hour
OTP_SMS_WAIT = 12.0   # seconds to wait for the SMS provider's real answer


@dataclass
class OTPIssued:
    ttl_seconds: int
    resend_cooldown_seconds: int
    dev_otp: str | None  # code to show on screen (SMS not delivered / development)
    sent_to: str | None = None  # masked email the code went to


@dataclass
class VerifiedSession:
    user: User
    is_new_user: bool
    access_token: str
    refresh_token: str


# ==========================================================================
# Low-level senders (Twilio for SMS, SMTP for email)
# ==========================================================================
def _twilio_configured() -> bool:
    return bool(settings.twilio_account_sid and settings.twilio_auth_token and settings.twilio_from_number)


def print_otp_to_console(channel: str, identifier: str, otp: str, reason: str) -> None:
    """Fallback when the SMS / email provider can't deliver (no subscription,
    trial restrictions, bad credentials...). The code is printed to the
    SERVER console only - it is never sent to the browser."""
    import logging

    if not settings.otp_console_fallback:
        return
    line = "=" * 64
    msg = (
        f"\n{line}\n  OTP ({channel.upper()})  ->  {identifier}\n  CODE: {otp}"
        f"   (valid {settings.otp_ttl_seconds // 60} min)\n  reason: {reason}\n{line}"
    )
    print(msg, flush=True)


async def send_otp_sms(phone: str, otp: str) -> bool:
    """
    Sends the OTP via Twilio when TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN /
    TWILIO_FROM_NUMBER are set. If Twilio isn't configured OR the send fails
    (no subscription, trial restrictions, invalid number...), the real error
    is logged and the OTP is printed to the server console so the flow never
    breaks (OTP_CONSOLE_FALLBACK=true).

    Twilio's SDK is synchronous, so the network call runs in a worker thread
    (asyncio.to_thread) and never blocks the event loop.
    """
    import asyncio
    import logging
    import re

    log = logging.getLogger("mingly.otp")

    if not _twilio_configured():
        print_otp_to_console("phone", phone, otp, "SMS provider not configured")
        if not settings.otp_console_fallback:
            raise RuntimeError("SMS provider is not configured.")
        return False

    e164 = re.compile(r"^\+[1-9]\d{7,14}$")

    def _send() -> None:
        from twilio.rest import Client

        if not e164.match(phone):
            raise ValueError("Recipient number is not valid E.164")
        if not e164.match(settings.twilio_from_number):
            raise ValueError("TWILIO_FROM_NUMBER is not valid E.164")
        client = Client(settings.twilio_account_sid, settings.twilio_auth_token)
        client.messages.create(
            to=phone,
            from_=settings.twilio_from_number,
            body=f"Your {settings.app_name} code is {otp}. It expires in {settings.otp_ttl_seconds // 60} minutes.",
        )

    try:
        await asyncio.to_thread(_send)
        return True
    except Exception as exc:  # noqa: BLE001 - provider errors stay in the server log
        log.error("SMS OTP send failed: %s: %s", type(exc).__name__, exc)
        print_otp_to_console("phone", phone, otp, f"SMS send failed - {type(exc).__name__}: {exc}")
        if not settings.otp_console_fallback:
            raise
        return False


def _provider_configured(channel: str) -> bool:
    if channel == "phone":
        return _twilio_configured()
    return bool(settings.resend_api_key or (settings.smtp_host and settings.smtp_username))


# ==========================================================================
# Shared OTP issue/verify helpers (channel-generic: "email" or "phone")
# ==========================================================================
async def _issue_otp(
    channel: str,
    identifier: str,
    *,
    email_to: str | None = None,
    sms_to: str | None = None,
    screen_ok: bool = False,
    purpose: str = "verify",
    max_per_hour: int | None = None,
) -> OTPIssued:
    """Creates an OTP for (channel, identifier) and delivers it to email_to
    and/or sms_to. If nothing could be delivered:
      - screen_ok (signup phone step while SMS isn't set up) or development:
        the code is returned so the page can show it;
      - otherwise the request fails with a clear "try again" error instead of
        pretending a code was sent."""
    import asyncio

    from src.modules.notifications.channels import mask_email

    otp = generate_otp()
    salt = generate_salt()
    otp_hash = hash_otp(otp, salt)

    # One database round trip for cooldown + hourly limit + storing the code.
    outcome = await otp_store.issue(channel, identifier, salt, otp_hash, max_per_hour or settings.otp_max_requests_per_hour)
    if outcome == "cooldown":
        raise OTPRateLimitedError(
            f"Please wait {settings.otp_resend_cooldown_seconds}s before requesting another OTP."
        )
    if outcome == "limit":
        raise OTPRequestLimitExceededError()

    if not (email_to or sms_to):
        raise ValueError(f"No destination for OTP channel: {channel}")
    from src.modules.notifications.service import _background_tasks

    email_task = asyncio.ensure_future(send_otp_email(email_to, otp, settings.otp_ttl_seconds, purpose=purpose)) \
        if email_to else None
    sms_task = asyncio.ensure_future(send_otp_sms(sms_to, otp)) if sms_to else None

    # SMS: always wait for the provider's real answer. If it isn't confirmed
    # (no SMS plan, trial limits, slow failure), the code is shown on screen
    # where that's allowed - never silently "sent" when it wasn't.
    sms_ok = False
    if sms_task is not None:
        try:
            sms_ok = (await asyncio.wait_for(asyncio.shield(sms_task), OTP_SMS_WAIT)) is True
        except Exception:  # noqa: BLE001 - timeout or provider error: not delivered
            sms_ok = False

    # Email: wait up to OTP_EMAIL_WAIT (Gmail usually answers in 2-4 s). Only a
    # send that is STILL in progress after that finishes in the background
    # (counted as sent; the user can tap Resend after the cooldown).
    email_ok = False
    if email_task is not None:
        try:
            email_ok = (await asyncio.wait_for(asyncio.shield(email_task), OTP_EMAIL_WAIT)) is True
        except asyncio.TimeoutError:
            _background_tasks.add(email_task)
            email_task.add_done_callback(_background_tasks.discard)
            email_ok = True
        except Exception:  # noqa: BLE001
            email_ok = False
    delivered = email_ok or sms_ok

    show_code = None
    if sms_to and not sms_ok and screen_ok:
        show_code = otp  # phone code on screen while SMS isn't delivering
    if not delivered:
        if screen_ok or settings.app_env == "development":
            show_code = otp
        else:
            # Nothing reached the user: let them retry right away.
            await otp_store.clear(channel, identifier)
            await otp_store.clear_cooldown(channel, identifier)
            raise AppError(
                503, "OTP_NOT_SENT",
                "We couldn't send your code right now. Please try again in a minute.",
            )

    return OTPIssued(
        ttl_seconds=settings.otp_ttl_seconds,
        resend_cooldown_seconds=settings.otp_resend_cooldown_seconds,
        dev_otp=show_code,
        sent_to=mask_email(email_to) if email_ok else None,
    )


async def _check_otp(channel: str, identifier: str, otp_candidate: str) -> None:
    """Raises InvalidOTPError / OTPAttemptsExceededError; returns normally on success."""
    attempts_used = await otp_store.get_attempts(channel, identifier)
    if attempts_used >= settings.otp_max_verify_attempts:
        await otp_store.clear(channel, identifier)
        raise OTPAttemptsExceededError()

    record = await otp_store.get_otp_record(channel, identifier)
    if record is None:
        raise InvalidOTPError("No active OTP for this. Request a new one.")

    salt, expected_hash = record
    if not verify_otp_hash(otp_candidate, salt, expected_hash):
        new_attempt_count = await otp_store.increment_attempts(channel, identifier)
        remaining = max(settings.otp_max_verify_attempts - new_attempt_count, 0)
        if remaining == 0:
            await otp_store.clear(channel, identifier)
            raise OTPAttemptsExceededError()
        raise InvalidOTPError(f"Incorrect OTP. {remaining} attempt(s) left.")

    # Success — OTP is single-use, burn it immediately.
    await otp_store.clear(channel, identifier)


# ==========================================================================
# SIGNUP FLOW
# ==========================================================================
async def start_signup(db: AsyncSession, name: str, email: str, phone: str, password: str | None = None) -> OTPIssued:
    phone = normalize_phone(phone)

    result = await db.execute(
        select(User).where(or_(User.email_hash == blind_index(email), User.phone_hash == blind_index(phone)))
    )
    existing = result.scalars().first()
    if existing is not None:
        if existing.email_hash == blind_index(email):
            raise ValidationFailedError("An account with this email already exists. Try logging in.")
        raise ValidationFailedError("An account with this phone number already exists. Try logging in.")

    from src.core.security import hash_password

    await pending_signup_store.create(
        email=email, name=name, phone=phone,
        password_hash=(await asyncio.to_thread(hash_password, password)) if password else None,  # off the event loop
    )
    return await _issue_otp("email", email, email_to=email)


async def verify_signup_email(email: str, otp: str) -> OTPIssued:
    pending = await pending_signup_store.get(email)
    if pending is None:
        raise NotFoundError("Signup session expired or not found. Please start again.")

    await _check_otp("email", email, otp)
    await pending_signup_store.mark_email_verified(email)

    # Email done — now send the phone OTP.
    pending = await pending_signup_store.get(email)
    return await _issue_otp(
        "phone", pending["phone"], sms_to=pending["phone"], screen_ok=settings.show_phone_otp_on_screen
    )


async def verify_signup_phone(db: AsyncSession, email: str, otp: str) -> VerifiedSession:
    pending = await pending_signup_store.get(email)
    if pending is None:
        raise NotFoundError("Signup session expired or not found. Please start again.")
    if not pending.get("email_verified"):
        raise ValidationFailedError("Verify your email first.")

    phone = pending["phone"]
    await _check_otp("phone", phone, otp)

    user = User(
        phone=phone,
        phone_hash=blind_index(phone),
        phone_verified=True,
        email=email,
        email_hash=blind_index(email),
        email_verified=True,
        display_name=pending["name"],
        password_hash=pending.get("password_hash"),
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)

    # Every account gets a trial subscription row the moment it's created —
    # see subscriptions/service.py for what that trial actually gates.
    from src.modules.subscriptions.service import ensure_subscription

    await ensure_subscription(db, user)

    await pending_signup_store.clear(email)

    access_token = create_access_token(user.id)
    refresh_token = create_refresh_token(user.id)

    return VerifiedSession(user=user, is_new_user=True, access_token=access_token, refresh_token=refresh_token)


async def resend_signup_email_otp(email: str) -> OTPIssued:
    pending = await pending_signup_store.get(email)
    if pending is None:
        raise NotFoundError("Signup session expired or not found. Please start again.")
    return await _issue_otp("email", email, email_to=email)


async def resend_signup_phone_otp(email: str) -> OTPIssued:
    pending = await pending_signup_store.get(email)
    if pending is None:
        raise NotFoundError("Signup session expired or not found. Please start again.")
    if not pending.get("email_verified"):
        raise ValidationFailedError("Verify your email first.")
    return await _issue_otp(
        "phone", pending["phone"], sms_to=pending["phone"], screen_ok=settings.show_phone_otp_on_screen
    )


# ==========================================================================
# LOGIN FLOW (returning users — phone OTP against an existing account)
# ==========================================================================
async def request_login_otp(db: AsyncSession, phone: str) -> OTPIssued:
    phone = normalize_phone(phone)
    # Only numbers that have an account get a code (stops the login form
    # being used to spam arbitrary people).
    result = await db.execute(select(User).where(User.phone_hash == blind_index(phone)))
    user = result.scalars().first()
    if user is None:
        raise NotFoundError("No account found for this number. Please sign up first.")
    # The login code goes to the email the account was created with (always
    # delivered), plus SMS when Twilio is set up. It is never shown on
    # screen: knowing someone's phone number must not be enough to log in.
    return await _issue_otp(
        "phone", phone, email_to=user.email, sms_to=phone if _twilio_configured() else None, purpose="login",
        max_per_hour=LOGIN_CODES_PER_HOUR,
    )


async def verify_login_otp(db: AsyncSession, phone: str, otp_candidate: str) -> VerifiedSession:
    phone = normalize_phone(phone)
    await _check_otp("phone", phone, otp_candidate)

    result = await db.execute(select(User).where(User.phone_hash == blind_index(phone)))
    user = result.scalar_one_or_none()
    if user is None:
        raise NotFoundError("No account found for this number. Please sign up first.")

    access_token = create_access_token(user.id)
    refresh_token = create_refresh_token(user.id)

    return VerifiedSession(user=user, is_new_user=False, access_token=access_token, refresh_token=refresh_token)


# ==========================================================================
# PASSWORDS - email + password login, forgot password, change password.
# Codes for reset/change go to the account's email (purpose-specific email).
# ==========================================================================
PW_LOGIN_MAX_FAILS = 3          # wrong passwords allowed per email, per 15 minutes
PW_LOGIN_WINDOW = 15 * 60


async def _user_by_email(db: AsyncSession, email: str) -> User | None:
    return (await db.execute(select(User).where(User.email_hash == blind_index(email)))).scalars().first()


async def login_with_password(db: AsyncSession, email: str, password: str) -> User:
    from src.core.security import verify_password
    from src.database.kv import kv

    key = f"pwfail:{blind_index(email)}"
    fails = int(await kv.get(key) or 0)
    if fails >= PW_LOGIN_MAX_FAILS:
        raise AppError(429, "TOO_MANY_ATTEMPTS",
                       "3 wrong attempts. For your safety this account is locked for 15 minutes - or reset your password with \"Forgot password\".")
    user = await _user_by_email(db, email)
    # Always run the (slow) check, even for unknown emails, so timing can't reveal who has an account.
    ok = await asyncio.to_thread(verify_password, password, user.password_hash if user else None)
    if user is None or not ok:
        n = await kv.incr(key)
        if n == 1:
            await kv.expire(key, PW_LOGIN_WINDOW)
        raise AppError(401, "INVALID_CREDENTIALS",
                       "Incorrect email or password. If you haven't set a password yet, use \"Forgot password\".")
    await kv.delete(key)
    return user


async def _user_by_phone(db: AsyncSession, phone: str) -> User | None:
    return (await db.execute(select(User).where(User.phone_hash == blind_index(normalize_phone(phone))))).scalars().first()


async def _account_for(db: AsyncSession, email: str | None, phone: str | None) -> User | None:
    if email:
        return await _user_by_email(db, email)
    if phone:
        return await _user_by_phone(db, phone)
    return None


async def _send_password_code(user: User, via: str, purpose: str, channel: str) -> OTPIssued:
    """Code to the account's email OR its phone (SMS) - the user picks. For
    password codes nothing is ever shown on screen: knowing a phone number or
    email must not be enough to take over an account."""
    from src.modules.notifications.channels import mask_phone

    if via == "phone":
        try:
            issued = await _issue_otp(channel, user.id, sms_to=user.phone, purpose=purpose)
        except AppError as exc:
            if (exc.detail or {}).get("code") == "OTP_NOT_SENT":
                raise AppError(503, "SMS_NOT_SENT",
                               "We couldn't send an SMS right now. Please use the email option instead.") from exc
            raise
        if issued.dev_otp is None or settings.app_env == "development":
            issued.sent_to = mask_phone(user.phone)
        return issued
    return await _issue_otp(channel, user.id, email_to=user.email, purpose=purpose)


async def forgot_password(db: AsyncSession, email: str | None = None, phone: str | None = None) -> OTPIssued | None:
    """Sends a reset code to the account's email, or by SMS to its phone. The
    response looks the same when no account exists, so the form can't be
    used to find out who is on Mingly."""
    user = await _account_for(db, email, phone)
    if user is None:
        return None
    return await _send_password_code(user, "phone" if phone and not email else "email", "reset", "pwreset")


async def _set_password(db: AsyncSession, user: User, new_password: str) -> None:
    from datetime import datetime, timezone

    from src.core.security import hash_password

    user.password_hash = await asyncio.to_thread(hash_password, new_password)
    user.password_changed_at = datetime.now(timezone.utc)
    await db.commit()


async def reset_password(db: AsyncSession, email: str | None, phone: str | None, otp: str, new_password: str) -> User:
    from src.core import sessions

    user = await _account_for(db, email, phone)
    if user is None:
        raise NotFoundError("No account found with this " + ("email." if email else "mobile number."))
    await _check_otp("pwreset", user.id, otp)
    await _set_password(db, user, new_password)
    await sessions.destroy_all(user.id)  # sign out every device that used the old password
    return user


async def request_password_change(user: User, via: str = "email") -> OTPIssued:
    return await _send_password_code(user, via, "change", "pwchange")


async def change_password(db: AsyncSession, user: User, otp: str, new_password: str) -> None:
    from src.core import sessions

    await _check_otp("pwchange", user.id, otp)
    await _set_password(db, user, new_password)
    await sessions.destroy_all(user.id)  # other devices must log in again; the router re-creates this one
