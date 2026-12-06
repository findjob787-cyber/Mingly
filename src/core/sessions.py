"""
Login sessions - an opaque, unguessable session id in an HttpOnly cookie.

Why not a token in localStorage / the URL:
  - HttpOnly: page JavaScript (and therefore any injected script) can never
    read the session id, so it can't be stolen via XSS.
  - SameSite=Strict + Secure: never sent on cross-site requests, never over
    plain http (on https deployments), never appears in a URL or a log line.
  - Bound to the browser: the session remembers a hash of the User-Agent it
    was created with; a copied cookie used from another browser is rejected
    and the session is destroyed.
  - Server-side: the session lives in the database (kv_store, key = SHA-256 of the id, so even
    a database dump has no usable ids). Logout deletes it instantly.
  - Fixed lifetime: SESSION_TTL_DAYS (30). After that the user logs in again.

Two harmless, JS-readable companion cookies tell the frontend it is logged in
(mg_in=1) and who "me" is (mg_uid) - neither grants any access.
"""
import hashlib
import json
import secrets
import time

from fastapi import Request, Response

from src.config import get_settings
from src.database.kv import kv

settings = get_settings()

COOKIE = "mg_sid"
FLAG_COOKIE = "mg_in"
UID_COOKIE = "mg_uid"


def _ttl() -> int:
    return settings.session_ttl_days * 86400


def _skey(sid: str) -> str:
    return "sess:" + hashlib.sha256(sid.encode()).hexdigest()


def _ua_hash(request_or_headers) -> str:
    ua = request_or_headers.headers.get("user-agent", "") if hasattr(request_or_headers, "headers") else ""
    return hashlib.sha256(ua.encode()).hexdigest()[:32]


def is_https(request) -> bool:
    return request.url.scheme in ("https", "wss") or request.headers.get("x-forwarded-proto", "") == "https"


async def create(user_id: str, request: Request) -> str:
    sid = secrets.token_urlsafe(32)  # 256 bits of randomness
    data = {"uid": user_id, "ua": _ua_hash(request), "at": int(time.time())}
    pipe = kv.pipeline()
    pipe.set(_skey(sid), json.dumps(data), ex=_ttl())
    pipe.sadd(f"user_sessions:{user_id}", _skey(sid))
    pipe.expire(f"user_sessions:{user_id}", _ttl())
    await pipe.execute()
    return sid


async def resolve(request) -> str | None:
    """Returns the user id for the request's session cookie, or None."""
    sid = request.cookies.get(COOKIE)
    if not sid or len(sid) > 128:
        return None
    raw = await kv.get(_skey(sid))
    if not raw:
        return None
    data = json.loads(raw)
    if data.get("ua") != _ua_hash(request):
        # Cookie replayed from a different browser -> kill the session.
        await kv.delete(_skey(sid))
        return None
    return data.get("uid")


async def destroy(request) -> None:
    sid = request.cookies.get(COOKIE)
    if sid:
        raw = await kv.get(_skey(sid))
        await kv.delete(_skey(sid))
        if raw:
            await kv.srem(f"user_sessions:{json.loads(raw).get('uid')}", _skey(sid))


async def destroy_all(user_id: str) -> None:
    keys = await kv.smembers(f"user_sessions:{user_id}")
    if keys:
        await kv.delete(*keys)
    await kv.delete(f"user_sessions:{user_id}")


def set_cookies(response: Response, request: Request, sid: str, user_id: str) -> None:
    secure = is_https(request)
    age = _ttl()
    response.set_cookie(COOKIE, sid, max_age=age, httponly=True, secure=secure, samesite="strict", path="/")
    response.set_cookie(FLAG_COOKIE, "1", max_age=age, httponly=False, secure=secure, samesite="strict", path="/")
    response.set_cookie(UID_COOKIE, user_id, max_age=age, httponly=False, secure=secure, samesite="strict", path="/")


def clear_cookies(response: Response) -> None:
    for name in (COOKIE, FLAG_COOKIE, UID_COOKIE):
        response.delete_cookie(name, path="/")
