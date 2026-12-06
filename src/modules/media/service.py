"""
Profile photos stored in MongoDB (collection media), served at
/media/<id>.

Why not files on disk: a host like Render wipes the container's disk on every
deploy and restart (unless a paid persistent disk is mounted), so photos
saved as files disappear and every thumbnail turns into a 404. Rows in the
database survive.

photo_url(key) is the single place that decides whether a stored photo key
can actually be shown:
  /media/<id>             -> yes (in the database)
  /static/uploads/...     -> only if that old file still exists on this
                             server; otherwise None, so the UI shows the
                             person's initial and the profile checklist asks
                             them to add a photo again.
"""
from __future__ import annotations

import time
from collections import OrderedDict
from pathlib import Path

from src.database.orm import delete, select
from src.database.orm import AsyncSession

from src.core.exceptions import ValidationFailedError
from src.database.models import Media

BASE_DIR = Path(__file__).resolve().parents[3]
ALLOWED = {"image/jpeg", "image/png", "image/webp"}
MAX_BYTES = 8 * 1024 * 1024

# Small in-process cache of recently served images (bytes are immutable per id).
_CACHE: OrderedDict[str, tuple[bytes, str]] = OrderedDict()
_CACHE_MAX_BYTES = 64 * 1024 * 1024
_cache_bytes = 0

_legacy_seen: dict[str, tuple[bool, float]] = {}


def _sniff(data: bytes) -> str | None:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def media_id(key: str | None) -> str | None:
    if key and key.startswith("/media/"):
        return key[len("/media/"):].split("?", 1)[0] or None
    return None


def photo_url(key: str | None) -> str | None:
    """The URL to show for a stored photo key, or None if it can't be shown."""
    if not key:
        return None
    if key.startswith("/media/"):
        return key
    if key.startswith("/static/uploads/"):
        path = key.split("?", 1)[0]
        hit = _legacy_seen.get(path)
        if hit is None or time.monotonic() - hit[1] > 300:
            exists = (BASE_DIR / path.lstrip("/")).is_file()
            _legacy_seen[path] = (exists, time.monotonic())
        else:
            exists = hit[0]
        return key if exists else None
    return key


def photo_urls(*keys: str | None) -> list[str]:
    return [u for u in (photo_url(k) for k in keys) if u]


async def save_image(db: AsyncSession, owner_id: str, data: bytes, replaces: str | None = None) -> str:
    """Stores an image (caller commits) and returns its /media/<id> key.
    The image it replaces (if it was in the database) is deleted."""
    if not data:
        raise ValidationFailedError("The photo is empty. Please try again.")
    if len(data) > MAX_BYTES:
        raise ValidationFailedError("That photo is too large (max 8 MB).")
    mime = _sniff(data)
    if mime is None:
        raise ValidationFailedError("Only JPEG, PNG or WEBP photos are allowed.")
    row = Media(owner_id=owner_id, mime=mime, data=data, size=len(data))
    db.add(row)
    await db.flush()
    old = media_id(replaces)
    if old:
        await db.execute(delete(Media).where(Media.id == old, Media.owner_id == owner_id))
        _forget(old)
    fx, fy = await _focus(data)
    return f"/media/{row.id}?f={fx},{fy}"


async def _focus(data: bytes) -> tuple[int, int]:
    """Face position (x%, y%) so every crop of this photo keeps the face in view."""
    import asyncio

    try:
        from src.modules.face_verification.quality import face_focus

        return await asyncio.to_thread(face_focus, data)
    except Exception:  # noqa: BLE001 - never block an upload on this
        return 50, 33


async def backfill_focus(force: bool = False) -> int:
    """One-time: add the face position to photos uploaded before it existed."""
    from src.database.models import User
    from src.database.session import AsyncSessionLocal

    fixed = 0
    cols = ("profile_photo_key", "photo_key_2", "photo_key_3", "photo_key_4", "photo_key_5")
    async with AsyncSessionLocal() as db:
        users = (await db.execute(select(User).where(
            User.profile_photo_key.like("/media/%") | User.photo_key_2.like("/media/%")
            | User.photo_key_3.like("/media/%") | User.photo_key_4.like("/media/%")
            | User.photo_key_5.like("/media/%")))).scalars().all()
        for u in users:
            for col in cols:
                key = getattr(u, col)
                mid = media_id(key)
                if not mid or ("?f=" in key and not force):
                    continue
                found = await load(db, mid)
                if found is None:
                    continue
                fx, fy = await _focus(found[0])
                setattr(u, col, f"/media/{mid}?f={fx},{fy}")
                fixed += 1
        if fixed:
            await db.commit()
    return fixed


async def delete_all_for(db: AsyncSession, owner_id: str) -> None:
    await db.execute(delete(Media).where(Media.owner_id == owner_id))


def _forget(mid: str) -> None:
    global _cache_bytes
    item = _CACHE.pop(mid, None)
    if item:
        _cache_bytes -= len(item[0])


def _remember(mid: str, data: bytes, mime: str) -> None:
    global _cache_bytes
    if len(data) > _CACHE_MAX_BYTES // 8:
        return
    _CACHE[mid] = (data, mime)
    _cache_bytes += len(data)
    while _cache_bytes > _CACHE_MAX_BYTES and _CACHE:
        _, (d, _m) = _CACHE.popitem(last=False)
        _cache_bytes -= len(d)


async def load(db: AsyncSession, mid: str) -> tuple[bytes, str] | None:
    hit = _CACHE.get(mid)
    if hit:
        _CACHE.move_to_end(mid)
        return hit
    row = (await db.execute(select(Media.data, Media.mime).where(Media.id == mid))).first()
    if row is None:
        return None
    data, mime = bytes(row[0]), row[1]
    _remember(mid, data, mime)
    return data, mime
