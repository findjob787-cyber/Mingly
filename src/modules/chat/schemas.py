from datetime import datetime

from pydantic import BaseModel, Field


class AttachmentOut(BaseModel):
    id: str
    name: str
    mime: str
    size: int


class ChatMessageOut(BaseModel):
    id: str
    match_id: str
    sender_id: str
    body: str
    created_at: datetime
    read: bool = False
    kind: str = "TEXT"  # TEXT | IMAGE | FILE | CALL
    attachment: AttachmentOut | None = None
    # CALL entries (like WhatsApp's call lines): {"event": started|ended|missed|declined,
    # "media": audio|video, "duration": seconds, "caller_id": who started the call}
    call: dict | None = None


class AttachmentIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    mime: str = Field(min_length=3, max_length=100)
    data: str  # base64 file bytes (inside the encrypted request envelope)
    caption: str | None = Field(default=None, max_length=500)
