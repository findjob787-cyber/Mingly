"""
Chat — database + encryption side. Message bodies are AES-256-GCM encrypted
at rest with the match id as associated data, so a ciphertext copied into a
different conversation fails authentication instead of decrypting.
"""
import asyncio
import base64
import binascii
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from src.database.orm import select, update
from src.database.orm import AsyncSession

from src.core.encryption import decrypt_bytes, decrypt_text, encrypt_bytes, encrypt_text
from src.config import get_settings
from src.core.exceptions import ForbiddenError, NotFoundError, ValidationFailedError
from src.database.models import Block, ChatMessage, Match, User
from src.modules.chat.schemas import AttachmentOut, ChatMessageOut
from src.modules.subscriptions.service import require_can_message, require_plus

settings = get_settings()
# Outside /static on purpose: files are only reachable through the API, by
# the two members of the conversation, and are AES-256-GCM encrypted on disk.
ATTACH_DIR = Path(__file__).resolve().parents[3] / "data" / "chat_files"


async def get_match_for_member(db: AsyncSession, match_id: str, user_id: str) -> Match:
    match = (await db.execute(select(Match).where(Match.id == match_id))).scalar_one_or_none()
    if match is None or user_id not in (match.user_a_id, match.user_b_id):
        raise NotFoundError("This conversation is no longer available.")
    other = match.user_b_id if match.user_a_id == user_id else match.user_a_id
    blocked = (
        await db.execute(
            select(Block.id).where(
                ((Block.blocker_id == user_id) & (Block.blocked_id == other))
                | ((Block.blocker_id == other) & (Block.blocked_id == user_id))
            )
        )
    ).first()
    if blocked:
        raise ForbiddenError("This conversation is no longer available.")
    return match


async def get_partner(db: AsyncSession, match: Match, user_id: str) -> User | None:
    other = match.user_b_id if match.user_a_id == user_id else match.user_a_id
    return (await db.execute(select(User).where(User.id == other))).scalar_one_or_none()


async def get_history(db: AsyncSession, match_id: str, user_id: str, limit: int = 300) -> list[ChatMessageOut]:
    await get_match_for_member(db, match_id, user_id)
    rows = (
        await db.execute(
            select(ChatMessage)
            .where(ChatMessage.match_id == match_id)
            .order_by(ChatMessage.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    await mark_read(db, match_id, user_id)
    return [to_out(m) for m in reversed(rows)]


def call_details(m: ChatMessage) -> dict | None:
    """The call info stored in a CALL entry (None for ordinary messages)."""
    if (m.kind or "TEXT") != "CALL":
        return None
    try:
        data = json.loads(decrypt_text(m.body_encrypted, aad=m.match_id.encode()))
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001 - unreadable entry: show it as a plain call line
        return {"event": "ended", "media": "video", "duration": 0, "caller_id": m.sender_id}


def call_label(call: dict | None) -> str:
    """Short text for previews (chat list) - the chat itself builds its own wording."""
    if not call:
        return "Call"
    word = "Voice call" if call.get("media") == "audio" else "Video call"
    event = call.get("event")
    if event == "missed":
        return f"Missed {word.lower()}"
    if event == "declined":
        return f"{word} declined"
    if event == "started":
        return f"{word} started"
    secs = int(call.get("duration") or 0)
    return f"{word} ended" + (f" · {secs // 60}:{secs % 60:02d}" if secs else "")


async def log_call(db: AsyncSession, match_id: str, caller_id: str, event: str, media: str,
                   duration: int = 0) -> ChatMessageOut:
    """Writes a call line into the conversation, WhatsApp style:
    started (answered) / ended (with how long) / missed / declined.
    Only a missed call counts as unread for the other person."""
    payload = {"event": event, "media": "audio" if media == "audio" else "video",
               "duration": max(0, int(duration)), "caller_id": caller_id}
    now = datetime.now(timezone.utc)
    row = ChatMessage(
        id=str(uuid.uuid4()), match_id=match_id, sender_id=caller_id, kind="CALL",
        body_encrypted=encrypt_text(json.dumps(payload), aad=match_id.encode()),
        created_at=now, read_at=None if event == "missed" else now,
    )
    db.add(row)
    await db.commit()
    return to_out(row)


def to_out(m: ChatMessage) -> ChatMessageOut:
    kind = m.kind or "TEXT"
    call = call_details(m)
    return ChatMessageOut(
        id=m.id,
        match_id=m.match_id,
        sender_id=m.sender_id,
        body=call_label(call) if call is not None or kind == "CALL" else decrypt_text(m.body_encrypted, aad=m.match_id.encode()),
        call=call,
        created_at=m.created_at,
        read=m.read_at is not None,
        kind=kind,
        attachment=AttachmentOut(id=m.attachment_id, name=m.attachment_name or "file", mime=m.attachment_mime or "",
                                 size=m.attachment_size or 0) if m.attachment_id else None,
    )


async def mark_read(db: AsyncSession, match_id: str, reader_id: str) -> None:
    await db.execute(
        update(ChatMessage)
        .where(ChatMessage.match_id == match_id, ChatMessage.sender_id != reader_id, ChatMessage.read_at.is_(None))
        .values(read_at=datetime.now(timezone.utc))
    )
    await db.commit()


async def send_message(db: AsyncSession, match_id: str, sender_id: str, body: str, *, prechecked: bool = False) -> ChatMessageOut:
    """prechecked=True: the live socket already verified membership, blocks and
    the plan's chat limit for this conversation (re-checked every minute), so
    a message costs ONE database round trip - the insert."""
    from datetime import datetime, timezone

    body = (body or "").strip()
    if not body:
        raise ValidationFailedError("Message can't be empty.")
    body = body[:2000]

    if not prechecked:
        await can_send(db, match_id, sender_id)

    message = ChatMessage(
        id=str(uuid.uuid4()), match_id=match_id, sender_id=sender_id,
        body_encrypted=encrypt_text(body, aad=match_id.encode()), created_at=datetime.now(timezone.utc),
    )
    db.add(message)
    await db.commit()  # ids and time are set here, so no extra read-back query
    return ChatMessageOut(
        id=message.id, match_id=match_id, sender_id=sender_id, body=body, created_at=message.created_at, read=False
    )


async def can_send(db: AsyncSession, match_id: str, sender_id: str) -> None:
    """All the checks for writing in this conversation (membership, blocks,
    plan chat limit). Raises if not allowed."""
    await get_match_for_member(db, match_id, sender_id)
    sender = (await db.execute(select(User).where(User.id == sender_id))).scalar_one_or_none()
    if sender is None:
        raise ForbiddenError("Your session has ended. Please log in again.")
    await require_can_message(db, sender, match_id)


# --------------------------------------------------------------------------
# Attachments (Mingly Plus): photos + files up to CHAT_ATTACHMENT_MAX_MB
# --------------------------------------------------------------------------
# Only types that can never execute in the browser. (No HTML / SVG / JS.)
IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
FILE_TYPES = {
    "application/pdf", "text/plain", "application/zip",
    "application/msword", "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.ms-excel", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-powerpoint", "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "audio/mpeg", "audio/mp4", "video/mp4", "video/quicktime",
}


_BAD_NAME_CHARS = set(chr(c) for c in (92, 47, 58, 42, 63, 34, 60, 62, 124, 13, 10, 9))


def _att_path(match_id: str, att_id: str) -> Path:
    return ATTACH_DIR / match_id / f"{att_id}.bin"


def _write_encrypted(path: Path, data: bytes, aad: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encrypt_bytes(data, aad))


def _read_decrypted(path: Path, aad: bytes) -> bytes:
    return decrypt_bytes(path.read_bytes(), aad)


async def send_attachment(db: AsyncSession, match_id: str, sender: User, name: str, mime: str,
                          data_b64: str, caption: str | None) -> ChatMessageOut:
    require_plus(sender, "Sharing photos and files is a Mingly Plus feature. Upgrade to send attachments.")
    await get_match_for_member(db, match_id, sender.id)
    mime = mime.lower().strip()
    if mime not in IMAGE_TYPES | FILE_TYPES:
        raise ValidationFailedError("This file type isn't supported. Send photos, PDFs, documents, audio or video.")
    try:
        data = base64.b64decode(data_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValidationFailedError("The file couldn't be read. Please try again.") from exc
    max_bytes = settings.chat_attachment_max_mb * 1024 * 1024
    if not data:
        raise ValidationFailedError("The file is empty.")
    if len(data) > max_bytes:
        raise ValidationFailedError(f"Files can be up to {settings.chat_attachment_max_mb} MB.")

    att_id = str(uuid.uuid4())
    aad = f"{match_id}:{att_id}".encode()
    await asyncio.to_thread(_write_encrypted, _att_path(match_id, att_id), data, aad)

    safe_name = "".join(ch for ch in name if ch not in _BAD_NAME_CHARS)[:200] or "file"
    message = ChatMessage(
        match_id=match_id, sender_id=sender.id,
        body_encrypted=encrypt_text((caption or "").strip()[:500], aad=match_id.encode()),
        kind="IMAGE" if mime in IMAGE_TYPES else "FILE",
        attachment_id=att_id, attachment_name=safe_name, attachment_mime=mime, attachment_size=len(data),
    )
    db.add(message)
    await db.commit()
    await db.refresh(message)
    return to_out(message)


async def read_attachment(db: AsyncSession, match_id: str, user_id: str, att_id: str) -> dict:
    await get_match_for_member(db, match_id, user_id)
    m = (
        await db.execute(select(ChatMessage).where(ChatMessage.match_id == match_id, ChatMessage.attachment_id == att_id))
    ).scalar_one_or_none()
    path = _att_path(match_id, att_id)
    if m is None or not path.exists():
        raise NotFoundError("This file is no longer available.")
    data = await asyncio.to_thread(_read_decrypted, path, f"{match_id}:{att_id}".encode())
    return {"name": m.attachment_name, "mime": m.attachment_mime, "size": m.attachment_size,
            "data": base64.b64encode(data).decode()}
