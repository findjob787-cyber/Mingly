"""
Data models for MongoDB (see database/orm.py for how they map to collections).

Each class is one collection; each attribute one field of its documents.
Add fields here as later phases need them - existing documents simply read the
new field as None until they are written again.
"""
import enum
import uuid
from datetime import datetime, timezone

from src.database.orm import (
    Base,
    Boolean,
    DateTime,
    EncryptedString,
    Enum,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    Mapped,
    String,
    Text,
    UniqueConstraint,
    mapped_column,
    relationship,
)


def _uuid() -> str:
    return str(uuid.uuid4())


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------
# Users
# --------------------------------------------------------------------------
class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    # PII is AES-256-GCM encrypted at rest (EncryptedString). Lookups go
    # through the *_hash blind-index columns (HMAC-SHA256), never plaintext.
    phone: Mapped[str] = mapped_column(EncryptedString, nullable=False)
    phone_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    phone_verified: Mapped[bool] = mapped_column(default=False)
    email: Mapped[str] = mapped_column(EncryptedString, nullable=False)
    email_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    email_verified: Mapped[bool] = mapped_column(default=False)
    display_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # scrypt hash (core/security.hash_password). None = no password set yet:
    # the account logs in with phone OTP until one is set.
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    date_of_birth: Mapped[str | None] = mapped_column(EncryptedString, nullable=True)
    gender: Mapped[str | None] = mapped_column(String(20), nullable=True)
    bio: Mapped[str | None] = mapped_column(EncryptedString, nullable=True)
    profile_photo_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Up to 2 extra gallery photos picked from the phone (profile_photo_key
    # above is the live-camera selfie, shown first everywhere).
    photo_key_2: Mapped[str | None] = mapped_column(String(255), nullable=True)
    photo_key_3: Mapped[str | None] = mapped_column(String(255), nullable=True)
    photo_key_4: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Second selfie (taken with the front camera). Profiles need 5 pictures:
    # 2 selfies (profile_photo_key + photo_key_5) and 3 photos (keys 2-4).
    photo_key_5: Mapped[str | None] = mapped_column(String(255), nullable=True)
    profile_complete: Mapped[bool] = mapped_column(default=False)

    # Extra profile-setup fields
    language: Mapped[str | None] = mapped_column(String(50), nullable=True)
    height_cm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    skin_tone: Mapped[str | None] = mapped_column(String(30), nullable=True)
    # "Who are you interested in?" — spec 4.6. A hard eligibility filter in
    # discovery/service.py (unlike the softer matching-profile signals).
    interested_in: Mapped[str | None] = mapped_column(String(20), nullable=True)
    education_level: Mapped[str | None] = mapped_column(String(30), nullable=True)
    # Free text typed when education "Other" is picked, e.g. "CA Inter".
    education_note: Mapped[str | None] = mapped_column(String(100), nullable=True)
    work_title: Mapped[str | None] = mapped_column(String(100), nullable=True)
    work_company: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Matching preference — who shows up in THIS user's own swipe deck.
    preferred_min_age: Mapped[int] = mapped_column(Integer, default=18)
    preferred_max_age: Mapped[int] = mapped_column(Integer, default=60)

    # Onboarding wizard resume support (spec 3: "Store current_step and
    # completed_steps so a user can resume"). Index into the frontend's
    # STEPS array — see static/js/pages/onboarding_step.js.
    onboarding_step: Mapped[int] = mapped_column(Integer, default=0)

    # Location — captured once via the browser's Geolocation API (see
    # static/js/api.js:captureLocationAndSend), reverse-geocoded server
    # side to city/state/zip (see profiles/service.py:update_location).
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    city: Mapped[str | None] = mapped_column(String(100), nullable=True)
    state: Mapped[str | None] = mapped_column(String(100), nullable=True)
    zip_code: Mapped[str | None] = mapped_column(String(20), nullable=True)

    # Discovery + privacy settings
    max_distance_km: Mapped[int] = mapped_column(Integer, default=100)
    is_paused: Mapped[bool] = mapped_column(Boolean, default=False)  # hidden from everyone's deck
    show_distance: Mapped[bool] = mapped_column(Boolean, default=True)
    # Notification preferences
    notify_email: Mapped[bool] = mapped_column(Boolean, default=True)
    notify_sms: Mapped[bool] = mapped_column(Boolean, default=True)
    # Phone + email are PRIVATE by default. When the owner switches this on in
    # Settings, only people they are connected with (an accepted connection
    # request) can see them - never in chat lists, Discover or a public profile.
    share_contact: Mapped[bool] = mapped_column(Boolean, default=False)
    # Set once the "someone new who matches you joined" fan-out has run for
    # this user, so it never fires twice (e.g. on re-verification).
    join_announced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_active_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    face_verification: Mapped["FaceVerification | None"] = relationship(
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
        # Eager-load via a second SELECT whenever a User is fetched. Without
        # this, accessing user.face_verification as a plain attribute (as
        # profiles/service.py does) tries to lazy-load on demand, which the
        # async engine can't do outside an explicit await — it fails with
        # "MissingGreenlet: greenlet_spawn has not been called".
        lazy="selectin",
    )
    vehicles: Mapped[list["Vehicle"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    travel_plans: Mapped[list["TravelPlan"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    subscription: Mapped["Subscription | None"] = relationship(
        back_populates="user", uselist=False, cascade="all, delete-orphan", lazy="selectin"
    )
    matching_profile: Mapped["MatchingProfile | None"] = relationship(
        uselist=False, cascade="all, delete-orphan", lazy="selectin"
    )
    communication_styles: Mapped[list["UserCommunicationStyle"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin"
    )
    value_qualities: Mapped[list["UserValueQuality"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin"
    )
    interests: Mapped[list["UserInterest"]] = relationship(cascade="all, delete-orphan", lazy="selectin")
    prompts: Mapped[list["UserPrompt"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin", order_by="UserPrompt.position"
    )


# --------------------------------------------------------------------------
# Matching profile — relationship intention, behaviour, lifestyle habits,
# valued qualities and interests. Used by discovery/service.py to rank the
# swipe deck (soft compatibility signal), never as a hard filter on its
# own — only the age-range preference on User is a hard filter.
# --------------------------------------------------------------------------
class RelationshipIntention(str, enum.Enum):
    LONG_TERM = "LONG_TERM"
    MARRIAGE = "MARRIAGE"
    CASUAL = "CASUAL"
    FRIENDSHIP = "FRIENDSHIP"
    FIGURING_OUT = "FIGURING_OUT"
    LONG_TERM_OPEN_SHORT = "LONG_TERM_OPEN_SHORT"
    SHORT_TERM_OPEN_LONG = "SHORT_TERM_OPEN_LONG"
    COMPANIONSHIP = "COMPANIONSHIP"
    OTHER = "OTHER"  # + free-text relationship_note


class ConflictStyle(str, enum.Enum):
    TALK_CALMLY = "TALK_CALMLY"
    SHORT_BREAK_THEN_TALK = "SHORT_BREAK_THEN_TALK"
    WRITE_THOUGHTS_FIRST = "WRITE_THOUGHTS_FIRST"
    NEED_TIME_TO_PROCESS = "NEED_TIME_TO_PROCESS"
    STILL_LEARNING = "STILL_LEARNING"


class DrinkingHabit(str, enum.Enum):
    NEVER = "NEVER"
    RARELY = "RARELY"
    SOCIALLY = "SOCIALLY"
    REGULARLY = "REGULARLY"
    PREFER_NOT_TO_SAY = "PREFER_NOT_TO_SAY"


class SmokingHabit(str, enum.Enum):
    NON_SMOKER = "NON_SMOKER"
    OCCASIONALLY = "OCCASIONALLY"
    REGULAR_SMOKER = "REGULAR_SMOKER"
    TRYING_TO_QUIT = "TRYING_TO_QUIT"
    PREFER_NOT_TO_SAY = "PREFER_NOT_TO_SAY"


class ExerciseFrequency(str, enum.Enum):
    DAILY = "DAILY"
    FEW_TIMES_A_WEEK = "FEW_TIMES_A_WEEK"
    OCCASIONALLY = "OCCASIONALLY"
    RARELY = "RARELY"


class CommunicationStyle(str, enum.Enum):
    FREQUENT_CHECK_INS = "FREQUENT_CHECK_INS"
    THOUGHTFUL_MESSAGES = "THOUGHTFUL_MESSAGES"
    VOICE_CALLS = "VOICE_CALLS"
    FACE_TO_FACE = "FACE_TO_FACE"
    SPACE_DURING_BUSY_PERIODS = "SPACE_DURING_BUSY_PERIODS"


class ValueQuality(str, enum.Enum):
    HONESTY = "HONESTY"
    KINDNESS = "KINDNESS"
    HUMOUR = "HUMOUR"
    RELIABILITY = "RELIABILITY"
    CURIOSITY = "CURIOSITY"
    EMOTIONAL_AVAILABILITY = "EMOTIONAL_AVAILABILITY"
    INDEPENDENCE = "INDEPENDENCE"
    FAMILY_ORIENTATION = "FAMILY_ORIENTATION"


class InterestTopic(str, enum.Enum):
    TRAVEL = "TRAVEL"
    FOOD = "FOOD"
    MUSIC = "MUSIC"
    MOVIES = "MOVIES"
    SPORTS = "SPORTS"
    BOOKS = "BOOKS"
    GAMING = "GAMING"
    TECHNOLOGY = "TECHNOLOGY"
    NATURE = "NATURE"
    ART = "ART"
    FITNESS = "FITNESS"
    VOLUNTEERING = "VOLUNTEERING"


class MatchingProfile(Base):
    """
    One row per user — every column here is inherently single-valued
    (you pick exactly one relationship intention, one conflict style,
    etc.), so a flat table is already normalized. The genuinely
    multi-select answers (communication style, valued qualities,
    interests) get their own join tables below instead of a repeating
    group / comma-separated column.
    """
    __tablename__ = "matching_profiles"

    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), primary_key=True)
    relationship_intention: Mapped[RelationshipIntention | None] = mapped_column(
        Enum(RelationshipIntention), nullable=True
    )
    conflict_style: Mapped[ConflictStyle | None] = mapped_column(Enum(ConflictStyle), nullable=True)
    drinking: Mapped[DrinkingHabit | None] = mapped_column(Enum(DrinkingHabit), nullable=True)
    smoking: Mapped[SmokingHabit | None] = mapped_column(Enum(SmokingHabit), nullable=True)
    exercise_frequency: Mapped[ExerciseFrequency | None] = mapped_column(
        Enum(ExerciseFrequency), nullable=True
    )
    # "What are your long-term goals?" — free text; the structured half of
    # that question is relationship_intention above.
    long_term_goal_note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # Free text typed when "Other" is picked for relationship intention.
    relationship_note: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Up to 5 user-typed interests beyond the fixed InterestTopic list
    # (JSON array of strings).
    custom_interests: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class UserCommunicationStyle(Base):
    """One row per (user, chosen communication style) — a real many-to-many,
    not a comma-separated string column."""
    __tablename__ = "user_communication_styles"

    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), primary_key=True)
    style: Mapped[CommunicationStyle] = mapped_column(Enum(CommunicationStyle), primary_key=True)


class UserValueQuality(Base):
    __tablename__ = "user_value_qualities"

    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), primary_key=True)
    quality: Mapped[ValueQuality] = mapped_column(Enum(ValueQuality), primary_key=True)


class UserInterest(Base):
    __tablename__ = "user_interests"

    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), primary_key=True)
    interest: Mapped[InterestTopic] = mapped_column(Enum(InterestTopic), primary_key=True)


# --------------------------------------------------------------------------
# Face verification
# --------------------------------------------------------------------------
class VerificationStatus(str, enum.Enum):
    NOT_STARTED = "NOT_STARTED"
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"
    MANUAL_REVIEW = "MANUAL_REVIEW"
    REJECTED = "REJECTED"


class FaceVerification(Base):
    """
    Only the verification OUTCOME is stored here — never raw selfies or
    biometric templates/embeddings. See face_verification/service.py.
    """
    __tablename__ = "face_verifications"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), unique=True)
    provider: Mapped[str] = mapped_column(String(50), default="mock-provider")
    provider_reference: Mapped[str | None] = mapped_column(String(255), nullable=True)
    liveness_status: Mapped[VerificationStatus] = mapped_column(
        Enum(VerificationStatus), default=VerificationStatus.NOT_STARTED
    )
    selfie_match_status: Mapped[VerificationStatus] = mapped_column(
        Enum(VerificationStatus), default=VerificationStatus.NOT_STARTED
    )
    verification_status: Mapped[VerificationStatus] = mapped_column(
        Enum(VerificationStatus), default=VerificationStatus.NOT_STARTED
    )
    failure_reason_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    user: Mapped[User] = relationship(back_populates="face_verification")


# --------------------------------------------------------------------------
# Vehicles
# --------------------------------------------------------------------------
class VehicleType(str, enum.Enum):
    BIKE = "BIKE"
    CAR = "CAR"


class Vehicle(Base):
    __tablename__ = "vehicles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"))
    vehicle_type: Mapped[VehicleType] = mapped_column(Enum(VehicleType))
    brand: Mapped[str | None] = mapped_column(String(100), nullable=True)
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Registration number is sensitive — store it encrypted at rest in production
    # (see core/security.py for where to add field-level encryption) plus an
    # HMAC-keyed lookup hash for exact-match search without decrypting rows.
    registration_number_encrypted: Mapped[str] = mapped_column(String(255))
    registration_number_hash: Mapped[str] = mapped_column(String(64), index=True)
    number_plate_image_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ocr_confidence: Mapped[int | None] = mapped_column(Integer, nullable=True)  # stored as 0-100
    verification_status: Mapped[VerificationStatus] = mapped_column(
        Enum(VerificationStatus), default=VerificationStatus.PENDING
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    user: Mapped[User] = relationship(back_populates="vehicles")


# --------------------------------------------------------------------------
# Travel plans
# --------------------------------------------------------------------------
class TransportMode(str, enum.Enum):
    OWN_BIKE = "OWN_BIKE"
    OWN_CAR = "OWN_CAR"
    RENTAL_BIKE = "RENTAL_BIKE"
    RENTAL_CAR = "RENTAL_CAR"
    TRAIN = "TRAIN"
    BUS = "BUS"
    FLIGHT = "FLIGHT"
    WALKING = "WALKING"
    OTHER = "OTHER"


class TravelPlanStatus(str, enum.Enum):
    DRAFT = "DRAFT"
    PENDING_VERIFICATION = "PENDING_VERIFICATION"
    PUBLISHED = "PUBLISHED"
    FULL = "FULL"
    CANCELLED = "CANCELLED"
    COMPLETED = "COMPLETED"


class TravelPlan(Base):
    __tablename__ = "travel_plans"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"))
    origin: Mapped[str] = mapped_column(String(255))
    destination: Mapped[str] = mapped_column(String(255))
    transport_mode: Mapped[TransportMode] = mapped_column(Enum(TransportMode))
    vehicle_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("vehicles.id"), nullable=True)
    departure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    return_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    travel_budget: Mapped[int | None] = mapped_column(Integer, nullable=True)
    currency: Mapped[str] = mapped_column(String(10), default="INR")
    available_seats: Mapped[int | None] = mapped_column(Integer, nullable=True)
    purpose: Mapped[str | None] = mapped_column(String(255), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[TravelPlanStatus] = mapped_column(Enum(TravelPlanStatus), default=TravelPlanStatus.DRAFT)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    user: Mapped[User] = relationship(back_populates="travel_plans")
    vehicle: Mapped["Vehicle | None"] = relationship()
    documents: Mapped[list["TravelDocument"]] = relationship(back_populates="travel_plan", cascade="all, delete-orphan")


class TravelDocumentType(str, enum.Enum):
    VEHICLE_NUMBER_PLATE = "VEHICLE_NUMBER_PLATE"
    TRAIN_TICKET = "TRAIN_TICKET"
    BUS_TICKET = "BUS_TICKET"
    FLIGHT_TICKET = "FLIGHT_TICKET"


class TravelDocument(Base):
    """
    Uploaded evidence (ticket photo/PDF, number plate photo) + what the OCR
    pipeline extracted from it. OCR succeeding is NOT the same as the
    document being verified — see travel/service.py for why.
    """
    __tablename__ = "travel_documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    travel_plan_id: Mapped[str] = mapped_column(String(36), ForeignKey("travel_plans.id"))
    document_type: Mapped[TravelDocumentType] = mapped_column(Enum(TravelDocumentType))
    storage_key: Mapped[str] = mapped_column(String(255))
    extraction_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    ocr_confidence: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 0-100
    verification_status: Mapped[VerificationStatus] = mapped_column(
        Enum(VerificationStatus), default=VerificationStatus.PENDING
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    travel_plan: Mapped[TravelPlan] = relationship(back_populates="documents")


# --------------------------------------------------------------------------
# Discovery: likes + matches
# --------------------------------------------------------------------------
class SwipeDecision(str, enum.Enum):
    LIKE = "LIKE"
    SUPER_LIKE = "SUPER_LIKE"
    PASS = "PASS"


class ProfileLike(Base):
    """
    One row per swipe (LIKE or PASS) — doubles as "don't show this person
    again in the deck". A Match is created (see below) the moment both
    sides of a pair have LIKE'd each other.
    """
    __tablename__ = "profile_likes"
    __table_args__ = (UniqueConstraint("from_user_id", "to_user_id", name="uq_like_pair"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    from_user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), index=True)
    to_user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), index=True)
    decision: Mapped[SwipeDecision] = mapped_column(Enum(SwipeDecision), default=SwipeDecision.LIKE)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Match(Base):
    """
    Created once, the moment two users have both liked each other.
    user_a_id is always the lexicographically smaller of the two user ids —
    that's what the unique constraint relies on to stop duplicate matches
    (rather than trying to match on an unordered pair).
    """
    __tablename__ = "matches"
    __table_args__ = (UniqueConstraint("user_a_id", "user_b_id", name="uq_match_pair"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_a_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), index=True)
    user_b_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    user_a: Mapped[User] = relationship(foreign_keys=[user_a_id])
    user_b: Mapped[User] = relationship(foreign_keys=[user_b_id])


# --------------------------------------------------------------------------
# Chat — only between matched users. Message bodies are encrypted at rest
# (see core/encryption.py); nobody but the two matched users can decrypt
# or read them — not even by looking straight at the database.
# --------------------------------------------------------------------------
class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    match_id: Mapped[str] = mapped_column(String(36), ForeignKey("matches.id"), index=True)
    sender_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"))
    body_encrypted: Mapped[str] = mapped_column(Text)
    # TEXT | IMAGE | FILE. Attachment bytes live encrypted on disk (never in
    # /static); the file name is encrypted in the DB.
    kind: Mapped[str | None] = mapped_column(String(10), nullable=True, default="TEXT")
    attachment_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    attachment_name: Mapped[str | None] = mapped_column(EncryptedString, nullable=True)
    attachment_mime: Mapped[str | None] = mapped_column(String(100), nullable=True)
    attachment_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# --------------------------------------------------------------------------
# Events — user-created clubs / parties / meetups with a date & time.
# --------------------------------------------------------------------------
class EventType(str, enum.Enum):
    # Labels + order shown to people live in modules/events/types.py
    CLUB = "CLUB"
    PARTY = "PARTY"
    HOUSE_PARTY = "HOUSE_PARTY"
    KITTY_PARTY = "KITTY_PARTY"
    ROOFTOP = "ROOFTOP"
    DJ_NIGHT = "DJ_NIGHT"
    BAR_NIGHT = "BAR_NIGHT"
    KARAOKE = "KARAOKE"
    CONCERT = "CONCERT"
    OPEN_MIC = "OPEN_MIC"
    STANDUP = "STANDUP"
    GAME_NIGHT = "GAME_NIGHT"
    MOVIE_NIGHT = "MOVIE_NIGHT"
    COFFEE_DATE = "COFFEE_DATE"
    BRUNCH = "BRUNCH"
    FOOD_WALK = "FOOD_WALK"
    TREK = "TREK"
    ROAD_TRIP = "ROAD_TRIP"
    SPORTS = "SPORTS"
    FITNESS = "FITNESS"
    WORKSHOP = "WORKSHOP"
    NETWORKING = "NETWORKING"
    SPEED_DATING = "SPEED_DATING"
    FESTIVAL = "FESTIVAL"
    MEETUP = "MEETUP"
    OTHER = "OTHER"


class Event(Base):
    __tablename__ = "events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    creator_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), index=True)
    event_type: Mapped[EventType] = mapped_column(Enum(EventType), default=EventType.PARTY)
    title: Mapped[str] = mapped_column(String(150))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    location: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Exact spot picked from the place search (Geoapify). Only the host and
    # people who asked to join see the map / directions.
    place_address: Mapped[str | None] = mapped_column(String(300), nullable=True)
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Free text type when the host picks "Other" (cleaned up / spell-checked).
    custom_type: Mapped[str | None] = mapped_column(String(60), nullable=True)
    event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    # lazy="selectin" on both — events/service.py reads event.creator and
    # event.participants as plain attributes (not through an explicit
    # await), so both need to be eager-loaded the same way
    # User.face_verification is (see the comment there for why).
    creator: Mapped[User] = relationship(lazy="selectin")
    participants: Mapped[list["EventParticipant"]] = relationship(
        back_populates="event", cascade="all, delete-orphan", lazy="selectin"
    )


class EventParticipant(Base):
    __tablename__ = "event_participants"
    __table_args__ = (UniqueConstraint("event_id", "user_id", name="uq_event_participant"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    event_id: Mapped[str] = mapped_column(String(36), ForeignKey("events.id"), index=True)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), index=True)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    # PENDING = asked to join, APPROVED = host accepted (older rows: NULL = approved),
    # DECLINED = host said no.
    status: Mapped[str | None] = mapped_column(String(12), nullable=True, default="APPROVED")

    event: Mapped[Event] = relationship(back_populates="participants")
    user: Mapped[User] = relationship()


class EventMessage(Base):
    """Chat between an event's host and one member who asked to join
    (thread = event_id + member_id). Bodies are AES-256-GCM encrypted."""
    __tablename__ = "event_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    event_id: Mapped[str] = mapped_column(String(36), ForeignKey("events.id"), index=True)
    member_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), index=True)
    sender_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"))
    body_encrypted: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


# --------------------------------------------------------------------------
# Subscription / trial entitlements
# --------------------------------------------------------------------------
class SubscriptionStatus(str, enum.Enum):
    TRIAL = "TRIAL"
    ACTIVE = "ACTIVE"
    EXPIRED = "EXPIRED"


class Subscription(Base):
    """
    One row per user, created automatically at signup (see
    subscriptions/service.py). Tracks the 15-day free trial and, once paid,
    the current 30-day Stripe subscription window.
    """
    __tablename__ = "subscriptions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), unique=True)
    status: Mapped[SubscriptionStatus] = mapped_column(Enum(SubscriptionStatus), default=SubscriptionStatus.TRIAL)
    trial_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    trial_ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    subscription_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stripe_customer_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    razorpay_customer_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    stripe_subscription_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Free-tier usage counters — reset only by actually subscribing, not by
    # time. See subscriptions/service.py for the exact gate logic.
    profiles_viewed_count: Mapped[int] = mapped_column(Integer, default=0)
    distinct_chat_partners_count: Mapped[int] = mapped_column(Integer, default=0)
    # Super Like balance: free accounts start with FREE_SUPER_LIKES, every
    # Plus purchase adds its plan's bundle (NULL on old rows = free amount).
    super_like_credits: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Paid tier currently live (see subscriptions/service.py PLANS) and when
    # it started - chat-partner limits count from plan_started_at.
    plan_code: Mapped[str | None] = mapped_column(String(30), nullable=True)
    plan_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Plans bought while another one is running wait their turn: JSON list of
    # {"code", "starts_at", "ends_at"} (ISO, UTC), each starting when the one
    # before it ends. subscription_ends_at is the end of the last one.
    plan_queue: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    user: Mapped[User] = relationship(back_populates="subscription")


# --------------------------------------------------------------------------
# Profile prompts - "My ideal Sunday...", shown on the profile card.
# Answers are AES-256-GCM encrypted at rest.
# --------------------------------------------------------------------------
class UserPrompt(Base):
    __tablename__ = "user_prompts"
    __table_args__ = (UniqueConstraint("user_id", "position", name="uq_user_prompt_pos"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), index=True)
    position: Mapped[int] = mapped_column(Integer)  # 0..2
    question: Mapped[str] = mapped_column(String(120))
    answer: Mapped[str] = mapped_column(EncryptedString)


# --------------------------------------------------------------------------
# Safety: block + report
# --------------------------------------------------------------------------
class Block(Base):
    """A block in either direction hides both people from each other
    everywhere: deck, likes, matches, chat."""
    __tablename__ = "blocks"
    __table_args__ = (UniqueConstraint("blocker_id", "blocked_id", name="uq_block_pair"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    blocker_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), index=True)
    blocked_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Media(Base):
    """Uploaded profile photos, stored IN the database so they survive
    deploys and restarts (a host's local disk is wiped on every deploy).
    Served at /media/<id> - see modules/media. A new id per upload, so
    browsers can cache each one forever."""
    __tablename__ = "media"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: uuid.uuid4().hex)
    owner_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), index=True)
    mime: Mapped[str] = mapped_column(String(40), default="image/jpeg")
    data: Mapped[bytes] = mapped_column(LargeBinary)
    size: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class TrafficHourly(Base):
    """Request counts per hour for the admin charts (page / api / ws / error)."""
    __tablename__ = "traffic_hourly"

    hour: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    count: Mapped[int] = mapped_column(Integer, default=0)


class Connection(Base):
    """People directory: a connection request (like an Instagram follow
    request on a private account). Phone and email are shared ONLY once the
    other person accepts. One row per pair; status is a plain string
    (PENDING | ACCEPTED | DECLINED) so no database enum migration is needed."""
    __tablename__ = "connections"
    __table_args__ = (UniqueConstraint("requester_id", "addressee_id", name="uq_connection_pair"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    requester_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), index=True)
    addressee_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(12), default="PENDING", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ReportReason(str, enum.Enum):
    FAKE_PROFILE = "FAKE_PROFILE"
    INAPPROPRIATE = "INAPPROPRIATE"
    HARASSMENT = "HARASSMENT"
    SCAM = "SCAM"
    UNDERAGE = "UNDERAGE"
    OTHER = "OTHER"


class Report(Base):
    __tablename__ = "reports"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    reporter_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), index=True)
    reported_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), index=True)
    reason: Mapped[ReportReason] = mapped_column(Enum(ReportReason))
    details: Mapped[str | None] = mapped_column(EncryptedString, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


# --------------------------------------------------------------------------
# In-app notifications (bell). Email/SMS copies are sent separately by
# modules/notifications/service.py according to the user's preferences.
# --------------------------------------------------------------------------
class NotificationKind(str, enum.Enum):
    NEW_PERSON = "NEW_PERSON"  # someone new who matches you joined
    LIKE = "LIKE"
    SUPER_LIKE = "SUPER_LIKE"
    MATCH = "MATCH"
    MESSAGE = "MESSAGE"
    SYSTEM = "SYSTEM"


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), index=True)
    kind: Mapped[NotificationKind] = mapped_column(Enum(NotificationKind))
    actor_user_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id"), nullable=True)
    title: Mapped[str] = mapped_column(String(150))
    body: Mapped[str | None] = mapped_column(EncryptedString, nullable=True)
    link: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # What the notification is about, so the list can show a LIVE status:
    # "conn-in:<user id>" / "conn-out:<user id>" (connection requests),
    # "event:<event id>" (events you're interested in / hosting).
    ref: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


# --------------------------------------------------------------------------
# Payments (Razorpay). One row per checkout attempt; a subscription is only
# extended after the payment signature is verified server-side.
# --------------------------------------------------------------------------
class PaymentStatus(str, enum.Enum):
    CREATED = "CREATED"
    PAID = "PAID"
    FAILED = "FAILED"


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), index=True)
    plan_code: Mapped[str] = mapped_column(String(30))
    amount_paise: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(10), default="INR")
    days: Mapped[int] = mapped_column(Integer)
    provider: Mapped[str] = mapped_column(String(20), default="razorpay")
    order_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    payment_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    status: Mapped[PaymentStatus] = mapped_column(Enum(PaymentStatus), default=PaymentStatus.CREATED)
    method: Mapped[str | None] = mapped_column(String(30), nullable=True)
    card_last4: Mapped[str | None] = mapped_column(String(4), nullable=True)
    card_network: Mapped[str | None] = mapped_column(String(20), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# --------------------------------------------------------------------------
# AI companion chats - the feature was removed; the model stays only so that
# deleting an account also erases any old rows. Personas lived in code; only the
# conversation is stored. Messages are AES-256-GCM encrypted at rest.
# --------------------------------------------------------------------------
class CompanionMessage(Base):
    __tablename__ = "companion_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), index=True)
    companion_id: Mapped[str] = mapped_column(String(40), index=True)
    from_user: Mapped[bool] = mapped_column(Boolean, default=True)
    body: Mapped[str] = mapped_column(EncryptedString)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


# --------------------------------------------------------------------------
# Key-value store (database/kv.py): login sessions, OTPs, signups in progress,
# rate-limit counters. Expiring rows are cleaned up automatically.
# kind: "str" (plain value), "hash" (JSON object), "set" (JSON object of members).
# --------------------------------------------------------------------------
class KVStore(Base):
    __tablename__ = "kv_store"

    key: Mapped[str] = mapped_column(String(255), primary_key=True)
    kind: Mapped[str] = mapped_column(String(8), default="str")
    value: Mapped[str] = mapped_column(Text, default="")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # TTL index: see kv.py
