from fastapi import APIRouter, Depends, Request, Response

from src.core import sessions
from src.database.orm import AsyncSession

from src.database.session import get_db
from src.modules.authentication import service
from src.core.deps import get_current_user
from src.database.models import User
from src.modules.authentication.schemas import (
    ChangePasswordIn,
    ForgotPasswordIn,
    PasswordCodeIn,
    PasswordLoginIn,
    ResetPasswordIn,
    OTPRequestIn,
    OTPRequestOut,
    OTPVerifyIn,
    OTPVerifyOut,
    SignupResendIn,
    SignupStartIn,
    SignupStartOut,
    SignupVerifyEmailIn,
    SignupVerifyEmailOut,
    SignupVerifyPhoneIn,
    SignupVerifyPhoneOut,
    TokenPair,
)

router = APIRouter(prefix="/api/auth", tags=["authentication"])


# ==========================================================================
# SIGNUP — name + email + phone, verified one step at a time
# ==========================================================================
@router.post("/signup/start", response_model=SignupStartOut)
async def signup_start(payload: SignupStartIn, db: AsyncSession = Depends(get_db)):
    issued = await service.start_signup(db, payload.name, payload.email, payload.phone, payload.password)
    return SignupStartOut(
        message="Verification code sent to your email.",
        email_otp_ttl_seconds=issued.ttl_seconds,
        resend_available_in_seconds=issued.resend_cooldown_seconds,
        dev_otp=issued.dev_otp,
    )


@router.post("/signup/verify-email", response_model=SignupVerifyEmailOut)
async def signup_verify_email(payload: SignupVerifyEmailIn):
    issued = await service.verify_signup_email(payload.email, payload.otp)
    return SignupVerifyEmailOut(
        message="Email verified. Verification code sent to your phone.",
        phone_otp_ttl_seconds=issued.ttl_seconds,
        resend_available_in_seconds=issued.resend_cooldown_seconds,
        dev_otp=issued.dev_otp,
    )


@router.post("/signup/verify-phone", response_model=SignupVerifyPhoneOut)
async def signup_verify_phone(
    payload: SignupVerifyPhoneIn, request: Request, response: Response, db: AsyncSession = Depends(get_db)
):
    session = await service.verify_signup_phone(db, payload.email, payload.otp)
    sid = await sessions.create(session.user.id, request)
    sessions.set_cookies(response, request, sid, session.user.id)
    # The browser only gets the HttpOnly session cookie - no token in the body.
    return SignupVerifyPhoneOut(user_id=session.user.id, tokens=None)


@router.post("/signup/resend-email-otp", response_model=SignupStartOut)
async def signup_resend_email_otp(payload: SignupResendIn):
    issued = await service.resend_signup_email_otp(payload.email)
    return SignupStartOut(
        message="Verification code resent to your email.",
        email_otp_ttl_seconds=issued.ttl_seconds,
        resend_available_in_seconds=issued.resend_cooldown_seconds,
        dev_otp=issued.dev_otp,
    )


@router.post("/signup/resend-phone-otp", response_model=SignupVerifyEmailOut)
async def signup_resend_phone_otp(payload: SignupResendIn):
    issued = await service.resend_signup_phone_otp(payload.email)
    return SignupVerifyEmailOut(
        message="Verification code resent to your phone.",
        phone_otp_ttl_seconds=issued.ttl_seconds,
        resend_available_in_seconds=issued.resend_cooldown_seconds,
        dev_otp=issued.dev_otp,
    )


# ==========================================================================
# LOGIN — returning users, phone OTP against an existing account
# ==========================================================================
@router.post("/login/otp/request", response_model=OTPRequestOut)
async def login_request_otp(payload: OTPRequestIn, db: AsyncSession = Depends(get_db)):
    issued = await service.request_login_otp(db, payload.phone)
    return OTPRequestOut(
        message=f"Login code sent to {issued.sent_to}." if issued.sent_to else "Login code sent.",
        sent_to=issued.sent_to,
        otp_ttl_seconds=issued.ttl_seconds,
        resend_available_in_seconds=issued.resend_cooldown_seconds,
        dev_otp=issued.dev_otp,
    )


def next_route(user: User) -> str:
    """Where to land after logging in. Anyone who already set up their account
    (name, birthday, gender) goes straight to Discover - the app nudges them
    about anything still missing. Only brand-new accounts see the setup pages."""
    if user.profile_complete or (user.date_of_birth and user.gender and user.display_name):
        return "/home"
    return "/profile/setup"


@router.post("/login/otp/verify", response_model=OTPVerifyOut)
async def login_verify_otp(
    payload: OTPVerifyIn, request: Request, response: Response, db: AsyncSession = Depends(get_db)
):
    session = await service.verify_login_otp(db, payload.phone, payload.otp)
    sid = await sessions.create(session.user.id, request)
    sessions.set_cookies(response, request, sid, session.user.id)
    return OTPVerifyOut(
        user_id=session.user.id,
        is_new_user=session.is_new_user,
        profile_complete=session.user.profile_complete,
        next=next_route(session.user),
        tokens=None,
    )


@router.post("/logout")
async def logout(request: Request, response: Response):
    await sessions.destroy(request)
    sessions.clear_cookies(response)
    return {"success": True, "message": "You've been logged out."}


# ==========================================================================
# PASSWORDS
# ==========================================================================
@router.post("/login/password")
async def login_password(payload: PasswordLoginIn, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    user = await service.login_with_password(db, payload.email, payload.password)
    sid = await sessions.create(user.id, request)
    sessions.set_cookies(response, request, sid, user.id)
    return {"user_id": user.id, "profile_complete": user.profile_complete, "next": next_route(user), "message": "Welcome back!"}


@router.post("/password/forgot")
async def forgot_password(payload: ForgotPasswordIn, db: AsyncSession = Depends(get_db)):
    from src.core.exceptions import NotFoundError, ValidationFailedError

    if not (payload.email or payload.phone):
        raise ValidationFailedError("Enter your email or your mobile number.")
    issued = await service.forgot_password(db, payload.email, None if payload.email else payload.phone)
    where = "email" if payload.email else "mobile number"
    if issued is None:
        # Only send a code when the account really exists; otherwise say so.
        raise NotFoundError(f"No account found with this {where}. Check it, or create a new account.")
    return {
        "message": f"We've sent a 6-digit code to {issued.sent_to or 'your ' + where}.",
        "sent_to": issued.sent_to,
        "otp_ttl_seconds": issued.ttl_seconds,
        "resend_available_in_seconds": issued.resend_cooldown_seconds,
        "dev_otp": issued.dev_otp,
    }


@router.post("/password/reset")
async def reset_password(payload: ResetPasswordIn, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    user = await service.reset_password(db, payload.email, None if payload.email else payload.phone,
                                        payload.otp, payload.new_password)
    sid = await sessions.create(user.id, request)  # logged in with the new password
    sessions.set_cookies(response, request, sid, user.id)
    return {"user_id": user.id, "profile_complete": user.profile_complete, "next": next_route(user),
            "message": "Your password has been changed. Other devices have been signed out."}


@router.post("/password/change/request")
async def request_password_change(payload: PasswordCodeIn | None = None, user: User = Depends(get_current_user)):
    via = payload.via if payload else "email"
    issued = await service.request_password_change(user, via)
    return {"message": f"We sent a 6-digit code to {issued.sent_to or ('your phone' if via == 'phone' else 'your email')}.",
            "sent_to": issued.sent_to,
            "resend_available_in_seconds": issued.resend_cooldown_seconds, "dev_otp": issued.dev_otp}


@router.post("/password/change")
async def change_password(
    payload: ChangePasswordIn, request: Request, response: Response,
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    had_password = bool(user.password_hash)
    await service.change_password(db, user, payload.otp, payload.new_password)
    sid = await sessions.create(user.id, request)  # keep THIS device signed in
    sessions.set_cookies(response, request, sid, user.id)
    return {"message": ("Your password has been changed. Other devices have been signed out." if had_password
                        else "Password set. You can now log in with your email and password.")}
