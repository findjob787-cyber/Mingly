"""
Chat endpoints: history, attachments, and the live WebSocket room.

Each match is an isolated room with exactly two members (checked on every
connect). WebSocket: ws(s)://.../ws/chat/{match_id}?sid=<secure session id>
  - Authenticated by the HttpOnly session cookie - no token in the URL.
  - Every frame in both directions is AES-256-GCM encrypted with the
    per-tab secure-session key (AAD = "WS <match_id>").
  - Video calls: WebRTC media flows peer-to-peer and is end-to-end encrypted
    by the browsers (DTLS-SRTP); this socket only relays the call set-up
    ("call" / "rtc" frames) between the two members and never stores them.
"""
import asyncio
import json

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from src.database.orm import AsyncSession

from src.config import get_settings
from src.core import sessions
from src.core.deps import get_current_user
from src.core.exceptions import AppError
from src.core.secure_transport import decrypt_payload, encrypt_payload, get_session_key
from src.database.models import NotificationKind, User
from src.database.session import AsyncSessionLocal, get_db
from src.database.kv import publish_chat_message, subscribe_to_chat
from src.modules.ai.service import configured as ai_configured
from src.modules.chat import service
from src.modules.chat.schemas import AttachmentIn
from src.modules.discovery.service import to_card
from src.modules.notifications import service as notify
from src.modules.subscriptions.service import can_call, is_plus

router = APIRouter(tags=["chat"])
settings = get_settings()

# Frames relayed to the other member only, never stored.
_EPHEMERAL = {"typing", "call", "rtc"}

# One live call per conversation (this server process sees every call frame).
# {match_id: {"caller": user id, "media": "audio"|"video", "connected_at": float|None, "since": float}}
_calls: dict[str, dict] = {}
_RING_STALE_SECONDS = 75


async def _log_call_event(match_id: str, event: str, st: dict, duration: int = 0) -> None:
    """Save the call line and show it to both people right away."""
    try:
        async with AsyncSessionLocal() as db:
            out = await service.log_call(db, match_id, st["caller"], event, st["media"], duration)
        await publish_chat_message(match_id, json.dumps({"type": "message", "cid": None, **out.model_dump(mode="json")}))
    except Exception:  # noqa: BLE001 - a failed log line must never break the call itself
        pass


async def _track_call(match_id: str, user_id: str, action: str, media: str) -> None:
    import time

    now = time.monotonic()
    st = _calls.get(match_id)
    if action == "ring":
        if st is None or (st["connected_at"] is None and now - st["since"] > _RING_STALE_SECONDS):
            _calls[match_id] = {"caller": user_id, "media": media, "connected_at": None, "since": now}
        return                                   # repeated rings while it is already ringing: nothing new
    if st is None:
        return
    if action == "accept" and st["connected_at"] is None and user_id != st["caller"]:
        st["connected_at"] = now
        await _log_call_event(match_id, "started", st)
    elif action in ("decline", "busy") and st["connected_at"] is None and user_id != st["caller"]:
        _calls.pop(match_id, None)
        await _log_call_event(match_id, "declined" if action == "decline" else "missed", st)
    elif action == "end":
        _calls.pop(match_id, None)
        if st["connected_at"] is not None:
            await _log_call_event(match_id, "ended", st, int(now - st["connected_at"]))
        elif user_id == st["caller"]:
            await _log_call_event(match_id, "missed", st)      # caller hung up before it was answered
        else:
            await _log_call_event(match_id, "declined", st)


@router.get("/api/chat/{match_id}/history")
async def history(match_id: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    match = await service.get_match_for_member(db, match_id, user.id)
    partner = await service.get_partner(db, match, user.id)
    messages = await service.get_history(db, match_id, user.id)
    return {
        "me": user.id,
        "partner": to_card(user, partner) if partner else None,
        "messages": [m.model_dump() for m in messages],
        "features": {
            "plus": is_plus(user),
            "attachments": is_plus(user),
            "video_call": can_call(user),
            "attachment_max_mb": settings.chat_attachment_max_mb,
            "wingman": ai_configured(),
        },
    }


@router.post("/api/chat/{match_id}/attachments")
async def upload_attachment(
    match_id: str, payload: AttachmentIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
):
    msg = await service.send_attachment(db, match_id, user, payload.name, payload.mime, payload.data, payload.caption)
    await publish_chat_message(match_id, json.dumps({"type": "message", **msg.model_dump(mode="json")}))
    return {"message": "Sent.", "item": msg.model_dump(mode="json")}


@router.get("/api/chat/{match_id}/attachments/{att_id}")
async def download_attachment(
    match_id: str, att_id: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
):
    return await service.read_attachment(db, match_id, user.id, att_id)


@router.websocket("/ws/chat/{match_id}")
async def chat_ws(websocket: WebSocket, match_id: str, sid: str | None = None):
    user_id = await sessions.resolve(websocket)
    if not user_id:
        await websocket.close(code=4401)
        return

    key = await get_session_key(sid) if sid else None
    if key is None and settings.api_encryption_required:
        await websocket.close(code=4428)
        return
    aad = f"WS {match_id}"

    def pack(obj: dict) -> str:
        raw = json.dumps(obj, default=str).encode()
        return json.dumps(encrypt_payload(key, raw, aad)) if key else raw.decode()

    def unpack(text: str) -> dict:
        data = json.loads(text)
        if key:
            data = json.loads(decrypt_payload(key, data, aad))
        return data if isinstance(data, dict) else {}

    async with AsyncSessionLocal() as db:
        try:
            match = await service.get_match_for_member(db, match_id, user_id)
        except AppError:
            await websocket.close(code=4403)
            return
        me = await db.get(User, user_id)
        partner_id = match.user_b_id if match.user_a_id == user_id else match.user_a_id
        my_name = (me.display_name if me else None) or "Your match"

    await websocket.accept()
    from src.modules.admin import traffic

    traffic.record_ws()
    pubsub = await subscribe_to_chat(match_id)

    async def relay_messages():
        try:
            async for item in pubsub.listen():
                if item.get("type") != "message":
                    continue
                event = json.loads(item["data"])
                # Ephemeral frames go only to the OTHER member.
                if event.get("type") in _EPHEMERAL and event.get("sender_id") == user_id:
                    continue
                await websocket.send_text(pack(event))
        except asyncio.CancelledError:
            pass
        except Exception:  # noqa: BLE001 - socket closed mid-send
            pass

    relay_task = asyncio.create_task(relay_messages())
    checks_valid_until = 0.0  # message permission checks are cached for 60 s per socket

    async def send_error(code: str, message: str):
        await websocket.send_text(pack({"type": "error", "error": {"code": code, "message": message}}))

    try:
        while True:
            raw = await websocket.receive_text()
            if len(raw) > 200_000:
                await send_error("TOO_LARGE", "That message is too large.")
                continue
            try:
                incoming = unpack(raw)
            except Exception:  # noqa: BLE001
                await send_error("BAD_FRAME", "Message couldn't be verified. Please refresh.")
                continue

            kind = incoming.get("type")
            if kind == "ping":  # keep-alive so proxies never drop an idle chat
                await websocket.send_text(pack({"type": "pong"}))
                continue
            if kind not in (None, "message", "typing", "read", "call", "rtc"):
                continue  # unknown frame: ignore, never store it as a message
            if kind == "typing":
                await publish_chat_message(match_id, json.dumps({"type": "typing", "sender_id": user_id}))
                continue
            if kind == "read":
                async with AsyncSessionLocal() as db:
                    await service.mark_read(db, match_id, user_id)
                await publish_chat_message(match_id, json.dumps({"type": "read", "reader_id": user_id}))
                continue
            if kind == "call":
                action = str(incoming.get("action", ""))
                if action not in ("ring", "accept", "decline", "end", "busy"):
                    continue
                if action == "ring":
                    async with AsyncSessionLocal() as db:
                        caller = await db.get(User, user_id)
                        if caller is None or not can_call(caller):
                            await send_error("SUBSCRIPTION_REQUIRED", "Audio and video calls come with the ₹399 and ₹599 plans. Upgrade to start a call.")
                            continue
                        await notify.create(
                            db, partner_id, NotificationKind.SYSTEM, f"{my_name} is {'audio' if incoming.get('media') == 'audio' else 'video'} calling you",
                            "Open the chat to answer.", actor_user_id=user_id, link=f"/chat/{match_id}?call=1",
                        )
                        await db.commit()
                media = "audio" if incoming.get("media") == "audio" else "video"
                await publish_chat_message(match_id, json.dumps(
                    {"type": "call", "action": action, "sender_id": user_id, "name": my_name, "media": media}))
                await _track_call(match_id, user_id, action, media)
                continue
            if kind == "rtc":
                signal = incoming.get("signal")
                if isinstance(signal, dict):
                    await publish_chat_message(match_id, json.dumps({"type": "rtc", "signal": signal, "sender_id": user_id}))
                continue

            # Client's temporary id, echoed back so the instantly-shown bubble
            # is swapped for the saved one (no duplicate, no waiting).
            cid = str(incoming.get("cid", ""))[:40] or None
            async with AsyncSessionLocal() as db:
                try:
                    import time as _t

                    if _t.monotonic() >= checks_valid_until:  # full checks at most once a minute
                        await service.can_send(db, match_id, user_id)
                        checks_valid_until = _t.monotonic() + 60
                    message = await service.send_message(
                        db, match_id, user_id, str(incoming.get("body", "")), prechecked=True)
                except AppError as exc:
                    await websocket.send_text(pack({"type": "error", "error": exc.detail, "cid": cid}))
                    continue
                except Exception:  # noqa: BLE001
                    await websocket.send_text(pack({"type": "error", "cid": cid, "error": {
                        "code": "INTERNAL_ERROR", "message": "Your message wasn't sent. Please try again in a moment."}}))
                    continue

            await publish_chat_message(match_id, json.dumps({"type": "message", "cid": cid, **message.model_dump(mode="json")}))
    except WebSocketDisconnect:
        pass
    finally:
        # Someone closed the tab / lost connection in the middle of a call: end it properly.
        if match_id in _calls:
            await _track_call(match_id, user_id, "end", _calls[match_id]["media"])
        relay_task.cancel()
        try:
            await pubsub.unsubscribe()
            await pubsub.close()  # always unsubscribe (no leaks)
        except Exception:  # noqa: BLE001
            pass
