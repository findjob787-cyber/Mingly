"""
Per-user API pacing: at most API_RATE_PER_MINUTE requests per rolling minute.

Requests over the limit are NOT rejected (no 403/429 error screen). They wait
on the server until the oldest request in the window is a minute old, then
run - the user just sees the page loading a little longer ("buffering").

  - Key: the login session cookie (hashed), else the client IP.
  - Waiting is async (no thread blocked), capped at MAX_WAIT_SECONDS.
  - Health check, encryption handshake, payment webhooks and the 2-second
    badge poll (/api/live/) are never paced.
  - In-memory, per worker - no database or Redis round trip per request.
"""
from __future__ import annotations

import asyncio
import hashlib
import time
from collections import deque

API_RATE_PER_MINUTE = 40
WINDOW = 60.0
MAX_WAIT_SECONDS = 60.0
_EXEMPT = ("/api/health", "/api/secure/handshake", "/api/subscription/webhook", "/api/public/", "/api/live/",
           "/api/events/places")

_hits: dict[str, deque] = {}
_locks: dict[str, asyncio.Lock] = {}


def _key(scope) -> str:
    cookies = ""
    for k, v in scope.get("headers") or []:
        if k == b"cookie":
            cookies = v.decode("latin-1")
            break
    for part in cookies.split(";"):
        name, _, value = part.strip().partition("=")
        if name == "mg_sid" and value:
            return "s:" + hashlib.sha256(value.encode()).hexdigest()[:24]
    fwd = next((v.decode("latin-1") for k, v in scope.get("headers") or [] if k == b"x-forwarded-for"), "")
    ip = fwd.split(",")[0].strip() or ((scope.get("client") or ("?",))[0])
    return "ip:" + ip


async def wait_for_slot(key: str) -> float:
    """Takes a slot for this key, waiting if the last minute is full.
    Returns how long it waited (seconds)."""
    lock = _locks.setdefault(key, asyncio.Lock())
    waited = 0.0
    async with lock:  # one waiter per user at a time keeps the order fair
        q = _hits.setdefault(key, deque())
        while True:
            now = time.monotonic()
            while q and now - q[0] >= WINDOW:
                q.popleft()
            if len(q) < API_RATE_PER_MINUTE or waited >= MAX_WAIT_SECONDS:
                q.append(now)
                break
            pause = min(WINDOW - (now - q[0]) + 0.01, MAX_WAIT_SECONDS - waited)
            await asyncio.sleep(max(0.05, pause))
            waited += max(0.05, pause)
    if len(_hits) > 20_000:  # forget idle users
        cutoff = time.monotonic() - WINDOW
        for k in [k for k, d in _hits.items() if not d or d[-1] < cutoff]:
            _hits.pop(k, None)
            _locks.pop(k, None)
    return waited


class ApiPacingMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = scope.get("path", "")
            if path.startswith("/api/") and not path.startswith(_EXEMPT):
                await wait_for_slot(_key(scope))
        await self.app(scope, receive, send)
