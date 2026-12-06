"""
Shared FastAPI dependencies - primarily "who is the current user".

Browser requests are authenticated by the HttpOnly session cookie (see
core/sessions.py). A signed Bearer JWT is still accepted for API clients and
tests; browsers are never given one.

The user object comes from the in-memory user cache when possible (zero DB
round-trips) and activity is buffered in memory - see core/cache.py.
"""
from fastapi import Depends, Header, Request
from src.database.orm import AsyncSession

from src.core import cache, sessions
from src.core.exceptions import UnauthorizedError
from src.core.security import decode_token_safe
from src.database.models import User
from src.database.session import get_db


async def resolve_user_id(request: Request, authorization: str | None) -> str | None:
    uid = await sessions.resolve(request)
    if uid:
        return uid
    if authorization and authorization.lower().startswith("bearer "):
        payload = decode_token_safe(authorization.split(" ", 1)[1].strip())
        if payload and payload.get("type") == "access":
            return payload.get("sub")
    return None


async def get_current_user(
    request: Request,
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> User:
    uid = await resolve_user_id(request, authorization)
    if not uid:
        if request.cookies.get(sessions.FLAG_COOKIE) or authorization:
            raise UnauthorizedError("Your session has expired. Please log in again.")
        raise UnauthorizedError("Please log in to continue.")

    user = await cache.load_user(db, uid)
    if user is None:
        raise UnauthorizedError("Your session has expired. Please log in again.")

    await cache.touch_active(uid)  # buffered; flushed to the DB every minute
    return user
