import re

from pydantic import BaseModel, Field, field_validator


class OTPRequestIn(BaseModel):
    phone: str

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        digits_only = re.sub(r"\D", "", value)
        if len(digits_only) < 8 or len(digits_only) > 15:
            raise ValueError("Enter a valid phone number with country code.")
        return value


class OTPRequestOut(BaseModel):
    message: str
    otp_ttl_seconds: int
    resend_available_in_seconds: int
    # Login codes are never shown on screen in production (development only).
    dev_otp: str | None = None
    sent_to: str | None = None  # masked email the login code was sent to


class OTPVerifyIn(BaseModel):
    phone: str
    otp: str

    @field_validator("otp")
    @classmethod
    def validate_otp(cls, value: str) -> str:
        if not value.isdigit():
            raise ValueError("OTP must be numeric.")
        return value


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class OTPVerifyOut(BaseModel):
    user_id: str
    is_new_user: bool
    profile_complete: bool
    next: str | None = None
    tokens: TokenPair | None = None


class RefreshTokenIn(BaseModel):
    refresh_token: str


# --------------------------------------------------------------------------
# Signup flow: details -> verify email OTP -> verify phone OTP -> account
# created. Each step is a separate call so the UI can validate one field
# at a time instead of a single big form submit.
# --------------------------------------------------------------------------
def _norm_email(value: str) -> str:
    from src.core.security import is_valid_email, normalize_email

    normalized = normalize_email(value)
    if not is_valid_email(normalized):
        raise ValueError("Enter a valid email address.")
    return normalized


def _strong_password(value: str) -> str:
    from src.core.security import password_problem

    problem = password_problem(value)
    if problem:
        raise ValueError(problem)
    return value


class PasswordLoginIn(BaseModel):
    email: str
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def _v_email(cls, value: str | None) -> str | None:
        return _norm_email(value) if value else None


class ForgotPasswordIn(BaseModel):
    """Either email OR phone - the code goes to whichever one is given."""
    email: str | None = None
    phone: str | None = None

    @field_validator("email")
    @classmethod
    def _v_email(cls, value: str | None) -> str | None:
        return _norm_email(value) if value else None


class ResetPasswordIn(BaseModel):
    email: str | None = None
    phone: str | None = None
    otp: str = Field(min_length=4, max_length=8)
    new_password: str

    @field_validator("email")
    @classmethod
    def _v_email(cls, value: str | None) -> str | None:
        return _norm_email(value) if value else None
    @field_validator("new_password")
    @classmethod
    def _v_password(cls, value: str) -> str:
        return _strong_password(value)


class ChangePasswordIn(BaseModel):
    otp: str = Field(min_length=4, max_length=8)
    new_password: str

    @field_validator("new_password")
    @classmethod
    def _v_password(cls, value: str) -> str:
        return _strong_password(value)


class SignupStartIn(BaseModel):
    name: str
    email: str
    phone: str
    password: str | None = None  # optional here so older app versions still work

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str | None) -> str | None:
        return _strong_password(value) if value else None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 2:
            raise ValueError("Enter your name.")
        return value

    @field_validator("email")
    @classmethod
    def validate_email_format(cls, value: str) -> str:
        from src.core.security import is_valid_email, normalize_email

        normalized = normalize_email(value)
        if not is_valid_email(normalized):
            raise ValueError("Enter a valid email address.")
        return normalized

    @field_validator("phone")
    @classmethod
    def validate_phone_format(cls, value: str) -> str:
        digits_only = re.sub(r"\D", "", value)
        if len(digits_only) < 8 or len(digits_only) > 15:
            raise ValueError("Enter a valid phone number with country code.")
        return value


class SignupStartOut(BaseModel):
    message: str
    email_otp_ttl_seconds: int
    resend_available_in_seconds: int
    dev_otp: str | None = None  # dev-only, see email_service.send_otp_email()


class SignupVerifyEmailIn(BaseModel):
    email: str
    otp: str

    @field_validator("otp")
    @classmethod
    def validate_otp(cls, value: str) -> str:
        if not value.isdigit():
            raise ValueError("OTP must be numeric.")
        return value


class SignupVerifyEmailOut(BaseModel):
    message: str
    phone_otp_ttl_seconds: int
    resend_available_in_seconds: int
    dev_otp: str | None = None  # phone code shown on screen while SMS isn't delivered


class SignupVerifyPhoneIn(BaseModel):
    email: str
    otp: str

    @field_validator("otp")
    @classmethod
    def validate_otp(cls, value: str) -> str:
        if not value.isdigit():
            raise ValueError("OTP must be numeric.")
        return value


class SignupVerifyPhoneOut(BaseModel):
    user_id: str
    tokens: TokenPair | None = None


class SignupResendIn(BaseModel):
    email: str


class PasswordCodeIn(BaseModel):
    via: str = Field(default="email", pattern="^(email|phone)$")
