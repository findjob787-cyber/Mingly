"""
Key-value store on MongoDB (collection kv_store).

Everything short-lived lives here: login sessions, OTP codes, signups in
progress, per-tab encryption keys, rate-limit counters and small caches.
Every write goes straight to the database, so nothing is lost on a restart;
a TTL index removes expired entries by itself.

Speed: the keys read on EVERY request (the login session and the transport
key) and the pure caches (user cache, JSON cache) are also kept in this
process's memory, so a normal page load costs no extra database round-trip.
That memory layer is only used with a single worker (WEB_CONCURRENCY=1, the
default), where this process sees every write and the copy can't go stale.

Also in this module:
  - OTPStore / PendingSignupStore  - OTP codes and signups in progress
  - chat pub/sub                    - in-process broker (single worker)

Key layout for OTPs (per channel "email"/"phone" + identifier):
  otp:{channel}:{identifier}:hash        -> "{salt}:{hash}"  TTL = OTP_TTL_SECONDS
  otp:{channel}:{identifier}:attempts    -> verify attempts used, same TTL
  otp:{channel}:{identifier}:cooldown    -> "1"  TTL = OTP_RESEND_COOLDOWN_SECONDS
  otp:{channel}:{identifier}:req_count   -> requests in the current hour
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone

from pymongo import ReturnDocument, UpdateOne

from src.config import get_settings
from src.database.mongo import collection, get_database

settings = get_settings()
log = logging.getLogger("mingly.kv")

# One uvicorn worker -> this process sees every write, so an in-memory copy
# can never go stale. With several workers the memory layer is switched off.
SINGLE_PROCESS = int(os.environ.get("WEB_CONCURRENCY", "1") or 1) <= 1

# Read on every request: served from memory after the first read.
_HOT_PREFIXES = ("sess:", "secure:session:")
_HOT_TTL = 300.0
# Pure caches (user objects, small JSON): in Redis when REDIS_URL is set and
# reachable (shared by all workers), otherwise in this process's memory.
# Never stored in the database (caching a database row in the database is pointless).
_MEMORY_ONLY_PREFIXES = ("ucache:", "jcache:")
CACHE_TTL = 15 * 60  # cached data is re-read from the database after 15 minutes
# A cache must answer fast or be skipped: never let a slow Redis hold up a request.
CACHE_OP_TIMEOUT = 0.4


class _RedisCache:
    """Optional Redis for the pure caches above. Only cache data ever goes
    here, so if Redis is slow or down the app just reads the database -
    nothing is lost. Logins, OTPs and all real data stay in MongoDB."""

    RETRY_AFTER = 300.0

    def __init__(self):
        self.client = None
        self._down_until = 0.0

    @property
    def ok(self) -> bool:
        return self.client is not None and time.monotonic() >= self._down_until

    async def connect(self) -> None:
        url = (settings.redis_url or "").strip()
        if not url:
            log.info("Cache: REDIS_URL not set - caching in process memory")
            return
        try:
            import redis.asyncio as aioredis

            self.client = aioredis.from_url(
                url, decode_responses=True, socket_connect_timeout=5, socket_timeout=3,
                health_check_interval=30, retry_on_timeout=True,
            )
            await asyncio.wait_for(self.client.ping(), 8)
            log.info("Cache: Redis connected - profiles and feeds cached for %d min", CACHE_TTL // 60)
        except Exception as exc:  # noqa: BLE001
            log.error("Cache: Redis at REDIS_URL is not reachable (%s: %s) - caching in memory instead. "
                      "Check the URL (rediss:// for TLS providers like Upstash) and that this server may connect.",
                      type(exc).__name__, str(exc)[:160])
            self.client = None

    def _fail(self, exc: BaseException) -> None:
        if time.monotonic() >= self._down_until:
            log.warning("Cache: Redis error (%s) - using memory for %ds", type(exc).__name__, int(self.RETRY_AFTER))
        self._down_until = time.monotonic() + self.RETRY_AFTER

    async def get(self, key):
        try:
            return await asyncio.wait_for(self.client.get(key), CACHE_OP_TIMEOUT)
        except Exception as exc:  # noqa: BLE001
            self._fail(exc)
            return None

    async def set(self, key, value, ex) -> bool:
        try:
            await asyncio.wait_for(self.client.set(key, value, ex=int(ex or CACHE_TTL)), CACHE_OP_TIMEOUT)
            return True
        except Exception as exc:  # noqa: BLE001
            self._fail(exc)
            return False

    async def delete(self, *keys) -> int:
        try:
            return int(await asyncio.wait_for(self.client.delete(*keys), CACHE_OP_TIMEOUT))
        except Exception as exc:  # noqa: BLE001
            self._fail(exc)
            return 0

    async def close(self) -> None:
        if self.client is not None:
            try:
                await self.client.aclose()
            except Exception:  # noqa: BLE001
                pass

def _live() -> dict:
    """Filter for entries that have not expired (no expiry = never expires)."""
    return {"$or": [{"expires_at": None}, {"expires_at": {"$gt": datetime.now(timezone.utc)}}]}


def _enc(member) -> str:
    """Field names inside a hash/set document can't contain '.' or start with '$'."""
    return str(member).replace("%", "%25").replace(".", "%2E").replace("$", "%24")


def _dec(name: str) -> str:
    return name.replace("%24", "$").replace("%2E", ".").replace("%25", "%")


def _kv():
    return collection("kv_store")


def _exp(ex: int | None) -> datetime | None:
    return datetime.now(timezone.utc) + timedelta(seconds=int(ex)) if ex else None


class _LocalTTL:
    """Tiny in-process key -> value store with per-key expiry."""

    def __init__(self, max_items: int = 20_000):
        self._d: dict[str, tuple[object, float]] = {}
        self._max = max_items

    def get(self, key: str):
        item = self._d.get(key)
        if item is None:
            return None
        value, exp = item
        if exp and exp < time.monotonic():
            self._d.pop(key, None)
            return None
        return value

    def set(self, key: str, value, ttl: float | None) -> None:
        if len(self._d) >= self._max:
            now = time.monotonic()
            for k in [k for k, (_, e) in self._d.items() if e and e < now]:
                self._d.pop(k, None)
            if len(self._d) >= self._max:
                self._d.clear()
        self._d[key] = (value, time.monotonic() + ttl if ttl else 0.0)

    def delete(self, *keys: str) -> int:
        return sum(1 for k in keys if self._d.pop(k, None) is not None)


# --------------------------------------------------------------------------
# Chat pub/sub: in-process (a WebSocket and its partner live in this process)
# --------------------------------------------------------------------------
class _LocalBroker:
    def __init__(self):
        self.subs: dict[str, set[asyncio.Queue]] = {}

    def publish(self, channel: str, data: str) -> int:
        queues = self.subs.get(channel, set())
        for q in queues:
            q.put_nowait({"type": "message", "channel": channel, "data": data})
        return len(queues)


_broker = _LocalBroker()


class PubSub:
    def __init__(self):
        self._queue: asyncio.Queue = asyncio.Queue()
        self._channels: list[str] = []

    async def subscribe(self, *channels: str):
        for ch in channels:
            self._channels.append(ch)
            _broker.subs.setdefault(ch, set()).add(self._queue)

    async def listen(self):
        while True:
            yield await self._queue.get()

    async def unsubscribe(self, *channels: str):
        for ch in channels or list(self._channels):
            subs = _broker.subs.get(ch)
            if subs is not None:
                subs.discard(self._queue)
                if not subs:
                    _broker.subs.pop(ch, None)

    async def close(self):
        await self.unsubscribe()


# --------------------------------------------------------------------------
# The client
# --------------------------------------------------------------------------
class MongoKV:
    """get/set/incr/expire/sets/hashes with TTLs, on the kv_store collection."""

    backend = "mongodb"

    def __init__(self):
        self._local = _LocalTTL()
        self.cache = _RedisCache()

    async def startup(self) -> None:
        await self.cache.connect()
        try:  # expired entries are removed by MongoDB itself (checked about once a minute)
            await _kv().create_index("expires_at", expireAfterSeconds=0)
        except Exception as exc:  # noqa: BLE001 - reads ignore expired rows anyway
            log.warning("kv TTL index not created: %s", type(exc).__name__)

    @property
    def cache_backend(self) -> str:
        return "redis" if self.cache.ok else ("memory" if SINGLE_PROCESS else "none")

    def _memory_layer(self) -> bool:
        return SINGLE_PROCESS

    @staticmethod
    def _is_hot(key) -> bool:
        return isinstance(key, str) and key.startswith(_HOT_PREFIXES)

    def _memory_only(self, key) -> bool:
        """Pure cache key (Redis or process memory - never the database)."""
        return isinstance(key, str) and key.startswith(_MEMORY_ONLY_PREFIXES)

    def _hot(self, key) -> bool:
        return SINGLE_PROCESS and self._is_hot(key)

    # -- strings --
    async def get(self, key):
        if self._memory_only(key):
            if self.cache.ok:
                return await self.cache.get(key)
            return self._local.get(key) if SINGLE_PROCESS else None
        if self._hot(key):
            cached = self._local.get(key)
            if cached is not None:
                return cached
        doc = await _kv().find_one({"_id": key, "kind": "str", **_live()})
        val = None if doc is None else str(doc.get("value", ""))
        if val is not None and self._hot(key):
            self._local.set(key, val, _HOT_TTL)
        return val

    async def set(self, key, value, ex=None):
        if self._memory_only(key):
            if self.cache.ok and await self.cache.set(key, str(value), ex or CACHE_TTL):
                return True
            if SINGLE_PROCESS:
                self._local.set(key, str(value), ex or CACHE_TTL)
            return True
        await _kv().update_one(
            {"_id": key}, {"$set": {"kind": "str", "value": str(value), "expires_at": _exp(ex)}}, upsert=True
        )
        if self._hot(key):
            self._local.set(key, str(value), min(float(ex), _HOT_TTL) if ex else _HOT_TTL)
        return True

    async def delete(self, *keys):
        if not keys:
            return 0
        local_n = self._local.delete(*keys)
        cache_keys = [k for k in keys if self._memory_only(k)]
        if cache_keys and self.cache.ok:
            local_n += await self.cache.delete(*cache_keys)
        db_keys = [k for k in keys if not self._memory_only(k)]
        n = (await _kv().delete_many({"_id": {"$in": db_keys}})).deleted_count if db_keys else 0
        return max(n, local_n)

    async def exists(self, *keys):
        if all(self._memory_only(k) for k in keys):
            found = 0
            for k in keys:
                if await self.get(k) is not None:
                    found += 1
            return found
        return await _kv().count_documents({"_id": {"$in": list(keys)}, **_live()})

    async def incr(self, key, *, expires_at: datetime | None = None) -> int:
        """Atomic counter. An expired counter starts again from 1. ``expires_at``
        is applied only if the counter has no expiry yet."""
        coll = _kv()
        await coll.delete_one({"_id": key, "expires_at": {"$lte": datetime.now(timezone.utc)}})
        stage = {"kind": "str", "value": {"$toString": {"$add": [
            {"$convert": {"input": "$value", "to": "long", "onError": 0, "onNull": 0}}, 1]}}}
        if expires_at is not None:
            stage["expires_at"] = {"$ifNull": ["$expires_at", expires_at]}
        doc = await coll.find_one_and_update({"_id": key}, [{"$set": stage}], upsert=True,
                                             return_document=ReturnDocument.AFTER)
        return int(doc["value"])

    async def expire(self, key, seconds):
        res = await _kv().update_one({"_id": key, **_live()}, {"$set": {"expires_at": _exp(seconds)}})
        return res.matched_count > 0

    # -- hashes / sets (a sub-document of fields) --
    async def _merge(self, key, kind: str, fields: dict):
        coll = _kv()
        # a different kind of entry, or an expired one, starts from scratch
        await coll.delete_one({"_id": key, "$or": [{"kind": {"$ne": kind}},
                                                    {"expires_at": {"$lte": datetime.now(timezone.utc)}}]})
        await coll.update_one(
            {"_id": key},
            {"$set": {f"value.{_enc(f)}": v for f, v in fields.items()},
             "$setOnInsert": {"kind": kind, "expires_at": None}},
            upsert=True,
        )

    async def _load(self, key, kind: str) -> dict:
        doc = await _kv().find_one({"_id": key, "kind": kind, **_live()})
        value = (doc or {}).get("value") or {}
        return {_dec(k): v for k, v in value.items()} if isinstance(value, dict) else {}

    async def hset(self, name, key, value):
        await self._merge(name, "hash", {str(key): str(value)})
        return 1

    async def hgetall(self, name):
        return await self._load(name, "hash")

    async def sadd(self, name, *members):
        await self._merge(name, "set", {str(m): 1 for m in members})
        return len(members)

    async def smembers(self, name):
        return set((await self._load(name, "set")).keys())

    async def srem(self, name, *members):
        res = await _kv().update_one(
            {"_id": name, "kind": "set"}, {"$unset": {f"value.{_enc(m)}": "" for m in members}}
        )
        return res.modified_count

    async def ping(self):
        await get_database().command("ping")
        return True

    # -- pub/sub, pipeline --
    async def publish(self, channel: str, data: str) -> int:
        return _broker.publish(channel, data)

    def pubsub(self) -> PubSub:
        return PubSub()

    def pipeline(self) -> _Pipeline:
        return _Pipeline(self)

    async def close(self) -> None:
        await self.cache.close()


class _Pipeline:
    """Queues commands and runs them in order (kept for readable call sites)."""

    def __init__(self, client: MongoKV):
        self._client = client
        self._ops: list[tuple[str, tuple, dict]] = []

    def __getattr__(self, name):
        def queue(*args, **kwargs):
            self._ops.append((name, args, kwargs))
            return self

        return queue

    async def execute(self):
        return [await getattr(self._client, name)(*args, **kwargs) for name, args, kwargs in self._ops]


kv = MongoKV()


def _key(channel: str, identifier: str, suffix: str) -> str:
    return f"otp:{channel}:{identifier}:{suffix}"


class OTPStore:
    """OTP records, so the auth service never touches storage directly."""

    def __init__(self, client: MongoKV):
        self.client = client

    async def is_in_cooldown(self, channel: str, identifier: str) -> bool:
        return bool(await self.client.exists(_key(channel, identifier, "cooldown")))

    async def set_cooldown(self, channel: str, identifier: str) -> None:
        await self.client.set(
            _key(channel, identifier, "cooldown"), "1", ex=settings.otp_resend_cooldown_seconds
        )

    async def clear_cooldown(self, channel: str, identifier: str) -> None:
        await self.client.delete(_key(channel, identifier, "cooldown"))

    async def incr_request_count(self, channel: str, identifier: str) -> int:
        """Hourly counter: the first increment in the window sets the TTL."""
        key = _key(channel, identifier, "req_count")
        count = await self.client.incr(key)
        if count == 1:
            await self.client.expire(key, 3600)
        return count

    async def save_otp(self, channel: str, identifier: str, salt: str, otp_hash: str) -> None:
        await self.client.set(_key(channel, identifier, "hash"), f"{salt}:{otp_hash}", ex=settings.otp_ttl_seconds)
        await self.client.set(_key(channel, identifier, "attempts"), 0, ex=settings.otp_ttl_seconds)

    async def issue(self, channel: str, identifier: str, salt: str, otp_hash: str, max_per_hour: int) -> str:
        """Everything needed to issue an OTP in as few round-trips as possible: cooldown check, hourly counter, store
        the hashed code + attempt counter, start the resend cooldown.
        Returns "ok" | "cooldown" | "limit"."""
        k = lambda suffix: _key(channel, identifier, suffix)  # noqa: E731
        if await self.client.exists(k("cooldown")):
            return "cooldown"
        count = await self.client.incr(k("req_count"), expires_at=_exp(3600))
        if count > max_per_hour:
            return "limit"
        ttl, cool = _exp(settings.otp_ttl_seconds), _exp(settings.otp_resend_cooldown_seconds)
        await _kv().bulk_write([
            UpdateOne({"_id": k("hash")}, {"$set": {"kind": "str", "value": f"{salt}:{otp_hash}", "expires_at": ttl}}, upsert=True),
            UpdateOne({"_id": k("attempts")}, {"$set": {"kind": "str", "value": "0", "expires_at": ttl}}, upsert=True),
            UpdateOne({"_id": k("cooldown")}, {"$set": {"kind": "str", "value": "1", "expires_at": cool}}, upsert=True),
        ], ordered=False)
        return "ok"

    async def get_otp_record(self, channel: str, identifier: str) -> tuple[str, str] | None:
        """Returns (salt, hash) or None if no OTP is pending / it expired."""
        raw = await self.client.get(_key(channel, identifier, "hash"))
        if not raw or ":" not in raw:
            return None
        salt, otp_hash = raw.split(":", 1)
        return salt, otp_hash

    async def get_attempts(self, channel: str, identifier: str) -> int:
        value = await self.client.get(_key(channel, identifier, "attempts"))
        return int(value) if value is not None else 0

    async def increment_attempts(self, channel: str, identifier: str) -> int:
        return int(await self.client.incr(_key(channel, identifier, "attempts")))

    async def clear(self, channel: str, identifier: str) -> None:
        """After a successful verification, or to force a fresh OTP."""
        await self.client.delete(_key(channel, identifier, "hash"), _key(channel, identifier, "attempts"))


otp_store = OTPStore(kv)


# --------------------------------------------------------------------------
# Pending signup (name + email + phone, kept until BOTH email and phone are
# verified - only then is the User row created).
# --------------------------------------------------------------------------
PENDING_SIGNUP_TTL_SECONDS = 60 * 30  # 30 minutes to finish the whole signup flow


def _pending_key(email: str) -> str:
    return f"signup:pending:{email}"


class PendingSignupStore:
    def __init__(self, client: MongoKV):
        self.client = client

    async def create(self, email: str, name: str, phone: str, password_hash: str | None = None) -> None:
        # Only the scrypt HASH is kept (never the password), for 30 minutes.
        payload = {"name": name, "email": email, "phone": phone, "email_verified": False, "phone_verified": False,
                   "password_hash": password_hash}
        await self.client.set(_pending_key(email), json.dumps(payload), ex=PENDING_SIGNUP_TTL_SECONDS)

    async def get(self, email: str) -> dict | None:
        raw = await self.client.get(_pending_key(email))
        return json.loads(raw) if raw else None

    async def _mark(self, email: str, field: str) -> dict | None:
        record = await self.get(email)
        if record is None:
            return None
        record[field] = True
        await self.client.set(_pending_key(email), json.dumps(record), ex=PENDING_SIGNUP_TTL_SECONDS)
        return record

    async def mark_email_verified(self, email: str) -> dict | None:
        return await self._mark(email, "email_verified")

    async def mark_phone_verified(self, email: str) -> dict | None:
        return await self._mark(email, "phone_verified")

    async def clear(self, email: str) -> None:
        await self.client.delete(_pending_key(email))


pending_signup_store = PendingSignupStore(kv)


# --------------------------------------------------------------------------
# Chat pub/sub - see modules/chat/router.py
# --------------------------------------------------------------------------
def _chat_channel(match_id: str) -> str:
    return f"chat:{match_id}"


async def publish_chat_message(match_id: str, payload: str) -> None:
    await kv.publish(_chat_channel(match_id), payload)


async def subscribe_to_chat(match_id: str) -> PubSub:
    pubsub = kv.pubsub()
    await pubsub.subscribe(_chat_channel(match_id))
    return pubsub
