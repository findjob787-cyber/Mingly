from datetime import date

from pydantic import BaseModel, Field, field_validator

from src.config import get_settings
from src.core.text import BIO_MIN_WORDS, require_words

MIN_AGE_YEARS = 18


def _age_years(dob: date, today: date) -> int:
    years = today.year - dob.year
    # Subtract one if the birthday hasn't happened yet this year.
    if (today.month, today.day) < (dob.month, dob.day):
        years -= 1
    return years


class ProfileUpdateIn(BaseModel):
    """
    Name/email/phone are already captured + verified during signup — this
    only fills in the rest (DOB, gender, bio) before the profile can be
    marked complete.

    date_of_birth is validated here (18+) rather than trusted from the
    frontend's calendar widget — the widget stops most people, but the API
    is the only place that actually enforces it, since a request can always
    bypass client-side HTML attributes.
    """
    date_of_birth: str  # ISO date "YYYY-MM-DD"
    gender: str
    # Asked LAST in onboarding now (/profile/about), so optional here.
    bio: str | None = Field(default=None, max_length=1000)
    language: str | None = Field(default=None, max_length=50)
    height_cm: int | None = Field(default=None, ge=90, le=250)
    skin_tone: str | None = Field(default=None, max_length=30)
    # The two-handle slider on profile setup — "show me people aged
    # preferred_min_age to preferred_max_age". Deck filtering lives in
    # discovery/service.py:get_deck.
    preferred_min_age: int = Field(default=18, ge=18, le=100)
    preferred_max_age: int = Field(default=60, ge=18, le=100)

    @field_validator("bio")
    @classmethod
    def _bio_min_words(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return require_words(value, BIO_MIN_WORDS, "Your bio")

    @field_validator("date_of_birth")
    @classmethod
    def _must_be_18_or_older(cls, value: str) -> str:
        try:
            dob = date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("date_of_birth must be an ISO date, e.g. 1999-06-15.") from exc
        if dob > date.today():
            raise ValueError("date_of_birth can't be in the future.")
        if _age_years(dob, date.today()) < MIN_AGE_YEARS:
            raise ValueError(
                f"You must be at least {MIN_AGE_YEARS} years old to use {get_settings().app_name}."
            )
        return value


class ProfileOut(BaseModel):
    id: str
    has_password: bool = False
    phone: str
    email: str
    display_name: str | None
    date_of_birth: str | None
    gender: str | None
    bio: str | None
    profile_photo_key: str | None
    photo_key_2: str | None
    photo_key_3: str | None
    photo_key_4: str | None = None
    photo_key_5: str | None = None  # second selfie
    profile_complete: bool
    face_verified: bool
    language: str | None
    height_cm: int | None
    skin_tone: str | None
    preferred_min_age: int
    preferred_max_age: int
    city: str | None
    state: str | None
    zip_code: str | None
    latitude: float | None
    longitude: float | None
    interested_in: str | None = None
    work_title: str | None = None
    work_company: str | None = None
    education_level: str | None = None
    max_distance_km: int = 100
    is_paused: bool = False
    show_distance: bool = True
    notify_email: bool = True
    notify_sms: bool = True
    share_contact: bool = False  # phone + email visible to my connections (off by default)
    phone_verified: bool = False
    email_verified: bool = False
    onboarding_step: int = 0
    prompts: list[dict] = []
    completeness: dict = {}
    plan: dict = {}

    class Config:
        from_attributes = True


class LocationUpdateIn(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class ProfileEditIn(BaseModel):
    """Partial edit from the Edit Profile page - only sent fields change."""
    display_name: str | None = Field(default=None, min_length=2, max_length=60)
    bio: str | None = Field(default=None, max_length=1000)
    language: str | None = Field(default=None, max_length=50)
    height_cm: int | None = Field(default=None, ge=90, le=250)
    work_title: str | None = Field(default=None, max_length=100)
    work_company: str | None = Field(default=None, max_length=100)

    @field_validator("bio")
    @classmethod
    def _bio_min_words(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return require_words(value, BIO_MIN_WORDS, "Your bio")


class SettingsIn(BaseModel):
    preferred_min_age: int | None = Field(default=None, ge=18, le=100)
    preferred_max_age: int | None = Field(default=None, ge=18, le=100)
    max_distance_km: int | None = Field(default=None, ge=1, le=10000)
    interested_in: str | None = None  # MEN | WOMEN | EVERYONE
    is_paused: bool | None = None
    show_distance: bool | None = None
    notify_email: bool | None = None
    notify_sms: bool | None = None
    share_contact: bool | None = None  # show my phone + email to my connections


class PromptIn(BaseModel):
    question: str = Field(min_length=3, max_length=120)
    answer: str = Field(min_length=1, max_length=200)


class PromptsIn(BaseModel):
    prompts: list[PromptIn] = Field(default_factory=list, max_length=3)
