"""
Fast path for the hottest reads. MongoDB is the source of truth and
every write goes there immediately; this layer only avoids repeat work:

1. Logged-in user cache  (ucache:<id>, TTL 30 min, in process memory)
   Loading a user with all their profile data costs ~8 DB round-trips. The
   loaded object is kept (encrypted) in memory and re-attached to the
   request's DB session without touching the DB. ANY committed change to a
   user or a row that belongs to them invalidates it immediately via a
   session commit hook (database/orm.py).

2. "Last active" write buffer
   Instead of an UPDATE on every request, activity timestamps are buffered in
   memory and written to MongoDB in one batch every 60 seconds (and on
   shutdown). Worst case after a hard crash: an "Active now" badge is a minute
   stale - no user data is involved.

3. Small JSON cache helpers (cache_get_json / cache_set_json) with explicit
   invalidation.
"""
import asyncio
import base64
import json
import logging
import pickle
import time
from datetime import datetime, timezone

from src.database.orm import AsyncSession, listens_for, select, update

from src.core.encryption import decrypt_text, encrypt_text
from src.database.models import User
from src.database.kv import kv

log = logging.getLogger("mingly.cache")

USER_TTL = 15 * 60  # cached user objects are re-read from the DB every 15 minutes
ACTIVITY_FLUSH_SECONDS = 15 * 60  # 'last active' times are written in one batch every 15 minutes
_AAD = b"mingly-user-cache-v1"


def _ukey(uid: str) -> str:
    return f"ucache:{uid}"


# --------------------------------------------------------------------------
# 1. User cache
# --------------------------------------------------------------------------
async def _get_cached(uid: str) -> User | None:
    raw = await kv.get(_ukey(uid))
    if not raw:
        return None
    try:
        return pickle.loads(base64.b64decode(decrypt_text(raw, aad=_AAD)))
    except Exception:  # noqa: BLE001 - schema changed / corrupt: just reload
        await kv.delete(_ukey(uid))
        return None


async def _put_cached(user: User) -> None:
    try:
        blob = encrypt_text(base64.b64encode(pickle.dumps(user)).decode(), aad=_AAD)
        await kv.set(_ukey(user.id), blob, ex=USER_TTL)
    except Exception as exc:  # noqa: BLE001 - cache is best-effort
        log.warning("user cache store failed: %s", type(exc).__name__)


# user id -> monotonic time until which the cached copy must be ignored.
# Set the instant a change to that user commits, so e.g. a just-uploaded
# photo shows on the very next request, even before the (async) Redis
# delete has finished.
_changed_until: dict[str, float] = {}
_FRESH_WINDOW = 10.0


# Accounts an admin just deleted: blocked at once (their next request is
# logged out), while the database delete finishes in the background.
_deleted: set[str] = set()


async def forget_deleted_user(uid: str) -> None:
    """Step 1 of an admin delete: block the account in this process and drop
    every cached copy (Redis / memory) right now."""
    _deleted.add(uid)
    await invalidate_user(uid)


def deletion_finished(uid: str) -> None:
    _deleted.discard(uid)  # the document is gone from the database; nothing left to block


async def load_user(db: AsyncSession, uid: str) -> User | None:
    if uid in _deleted:
        return None  # being deleted by an admin: treat as logged out
    until = _changed_until.get(uid)
    if until and until > time.monotonic():
        cached = None  # just changed: read straight from the database
    else:
        _changed_until.pop(uid, None)
        cached = await _get_cached(uid)
    if cached is not None:
        # Attach to this request's session with zero queries.
        return await db.merge(cached, load=False)
    user = (await db.execute(select(User).where(User.id == uid))).scalar_one_or_none()
    if user is not None:
        await _put_cached(user)
    return user


async def invalidate_user(*uids: str) -> None:
    keys = [_ukey(u) for u in uids if u]
    if keys:
        await kv.delete(*keys)
        for u in uids:
            if u:
                await kv.delete(f"jcache:{u}:me", f"jcache:{u}:unread")


def _owner_ids(obj) -> set[str]:
    if isinstance(obj, User):
        return {obj.id} if obj.id else set()
    out = set()
    for attr in ("user_id",):
        v = getattr(obj, attr, None)
        if isinstance(v, str):
            out.add(v)
    return out


@listens_for("before_flush")
def _collect_dirty_users(session, flush_context, instances):
    ids = session.info.setdefault("mg_inv_users", set())
    for obj in list(session.new) + list(session.dirty) + list(session.deleted):
        ids |= _owner_ids(obj)


@listens_for("after_commit")
def _invalidate_after_commit(session):
    ids = session.info.pop("mg_inv_users", None)
    if not ids:
        return
    # Dropped right now, so the very next request already sees the change.
    stamp = time.monotonic() + _FRESH_WINDOW
    for u in ids:
        _changed_until[u] = stamp
    if len(_changed_until) > 10_000:
        _changed_until.clear()
    kv._local.delete(*(k for u in ids for k in (_ukey(u), f"jcache:{u}:me", f"jcache:{u}:unread")))
    if kv._memory_layer() and not kv.cache.ok:
        return
    try:  # several workers: the cache is shared, delete it there too
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    loop.create_task(invalidate_user(*ids))


@listens_for("after_rollback")
def _forget_after_rollback(session):
    session.info.pop("mg_inv_users", None)


# --------------------------------------------------------------------------
# 2. Activity buffer
# --------------------------------------------------------------------------
_last_touch: dict[str, float] = {}
_mem_buf: dict[str, str] = {}  # user id -> last active (ISO), written every 60 s


def buffered_last_active(uid: str) -> datetime | None:
    """Activity not yet written to the DB (batched every 15 min), so the
    "Active now" badge stays accurate between batches."""
    iso = _mem_buf.get(uid)
    return datetime.fromisoformat(iso) if iso else None


async def touch_active(uid: str) -> None:
    now = time.time()
    if now - _last_touch.get(uid, 0) < 60:
        return
    _last_touch[uid] = now
    if len(_last_touch) > 50_000:  # bound memory
        _last_touch.clear()
    _mem_buf[uid] = datetime.now(timezone.utc).isoformat()


async def flush_active() -> int:
    from src.database.session import AsyncSessionLocal

    if not _mem_buf:
        return 0
    rows = dict(_mem_buf)
    _mem_buf.clear()
    try:
        async with AsyncSessionLocal() as db:
            for uid, iso in rows.items():
                await db.execute(update(User).where(User.id == uid).values(last_active_at=datetime.fromisoformat(iso)))
            await db.commit()
        return len(rows)
    except Exception as exc:  # noqa: BLE001 - put back, retried next cycle
        for uid, iso in rows.items():
            _mem_buf.setdefault(uid, iso)
        log.warning("activity flush failed (will retry): %s", type(exc).__name__)
        return 0


async def activity_flusher(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=ACTIVITY_FLUSH_SECONDS)
        except asyncio.TimeoutError:
            pass
        await flush_active()


# --------------------------------------------------------------------------
# 3. JSON cache helpers
# --------------------------------------------------------------------------
async def cache_get_json(key: str):
    raw = await kv.get(f"jcache:{key}")
    return json.loads(raw) if raw else None


async def cache_set_json(key: str, value, ttl: int = 900) -> None:
    await kv.set(f"jcache:{key}", json.dumps(value, default=str), ex=ttl)


async def cache_del(*keys: str) -> None:
    if keys:
        await kv.delete(*[f"jcache:{k}" for k in keys])
