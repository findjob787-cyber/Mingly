from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from src.core.text import EVENT_DESC_MIN_WORDS, require_words


class EventCreateIn(BaseModel):
    event_type: str = Field(default="PARTY", max_length=30)   # see modules/events/types.py
    custom_type: str | None = Field(default=None, max_length=60)  # when event_type is OTHER
    title: str = Field(min_length=3, max_length=150)
    description: str = Field(max_length=3000)
    location: str | None = Field(default=None, max_length=255)    # venue name shown on the card
    place_address: str | None = Field(default=None, max_length=300)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    event_at: datetime

    @field_validator("description")
    @classmethod
    def _desc_min_words(cls, value: str) -> str:
        return require_words(value, EVENT_DESC_MIN_WORDS, "Event description")

    @field_validator("event_at")
    @classmethod
    def _must_be_future(cls, value: datetime) -> datetime:
        now = datetime.now(value.tzinfo) if value.tzinfo else datetime.now()
        if value <= now:
            raise ValueError("The event time must be in the future.")
        return value


class EventOut(BaseModel):
    id: str
    creator_id: str
    creator_name: str | None
    event_type: str
    type_label: str = ""
    title: str
    description: str | None
    location: str | None
    event_at: datetime
    participant_count: int          # approved people (host included)
    joined: bool                    # approved (or host)
    my_status: str | None = None    # None | PENDING | APPROVED | DECLINED | HOST
    pending_count: int = 0          # host only: requests waiting
    creator_photo: str | None = None
    is_host: bool = False
    # exact spot: only for the host and people who asked to join
    has_map: bool = False
    place_address: str | None = None
    latitude: float | None = None
    longitude: float | None = None


class EventPerson(BaseModel):
    id: str
    display_name: str | None
    age: int | None = None
    city: str | None = None
    photo: str | None = None
    is_host: bool = False
    is_me: bool = False
    status: str | None = None       # APPROVED | PENDING (pending shown to the host only)


class EventDetailOut(EventOut):
    attendees: list[EventPerson] = []
    requests: list[EventPerson] = []   # host only


class EventMessageIn(BaseModel):
    body: str = Field(min_length=1, max_length=1000)


class EventMessageOut(BaseModel):
    id: str
    sender_id: str
    mine: bool
    body: str
    created_at: datetime


class EventThreadOut(BaseModel):
    event_id: str
    member_id: str
    other_name: str | None
    other_photo: str | None = None
    messages: list[EventMessageOut]
    used: int                 # messages I've sent in this chat
    limit: int | None         # None = unlimited (299+ plan)
    locked: bool
