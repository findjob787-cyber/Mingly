"""
Hidden admin panel.

  - Lives at /<ADMIN_PATH> (a long random slug from .env) - there is no
    /admin URL to guess. Without ADMIN_PATH (16+ chars), ADMIN_EMAIL and
    ADMIN_PASSWORD the panel doesn't exist at all (plain 404).
  - Login = ADMIN_EMAIL + ADMIN_PASSWORD from .env only (constant-time check,
    8 wrong tries per IP per 15 min). Session = random token in an HttpOnly,
    SameSite=Strict cookie scoped to the admin path, 8 hours.
  - Every change also needs the X-Admin header (a cross-site page can't send
    it), so links/forms on other sites can't act as the admin.
  - Users: list/search/filter, full detail, edit, delete, batch delete,
    "delete everything matching this filter" (typed confirmation).
  - Stats: totals + daily series (sign-ups, messages, likes, matches) and
    hourly request traffic for the charts.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from src.database.orm import func, or_, select
from src.database.orm import AsyncSession

from src.config import get_settings
from src.core.encryption import blind_index
from src.core.exceptions import AppError, NotFoundError, ValidationFailedError
from src.database.kv import kv
from src.database.mongo import collection
from src.database.models import ChatMessage, Match, Payment, PaymentStatus, ProfileLike, SwipeDecision, User
from src.database.session import get_db
from src.modules.discovery.scoring import age_of
from src.modules.media.service import photo_url

settings = get_settings()
log = logging.getLogger("mingly.admin")

ADMIN_PATH = (settings.admin_path or "").strip().strip("/")
ENABLED = len(ADMIN_PATH) >= 16 and bool(settings.admin_email and settings.admin_password)
COOKIE = "mg_adm"
SESSION_TTL = 8 * 3600
MAX_FAILS = 8

router = APIRouter(prefix=f"/{ADMIN_PATH}" if ENABLED else "/__admin_disabled__", include_in_schema=False)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _skey(token: str) -> str:
    return "admin:sess:" + hashlib.sha256(token.encode()).hexdigest()


async def require_admin(request: Request, x_admin: str | None = Header(default=None)) -> None:
    token = request.cookies.get(COOKIE)
    if not token or not await kv.get(_skey(token)):
        raise AppError(401, "ADMIN_LOGIN_REQUIRED", "Please log in.")
    if request.method != "GET" and x_admin != "1":
        raise AppError(403, "FORBIDDEN", "Missing admin header.")


# --------------------------------------------------------------------------
# Page + auth
# --------------------------------------------------------------------------
@router.get("", response_class=HTMLResponse)
async def admin_page(request: Request):
    from src.main import templates

    resp = templates.TemplateResponse(request, "admin.html", {"admin_base": f"/{ADMIN_PATH}"})
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    resp.headers["Cache-Control"] = "no-store"
    return resp


class LoginIn(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


@router.post("/api/login")
async def login(payload: LoginIn, request: Request, response: Response, x_admin: str | None = Header(default=None)):
    if x_admin != "1":
        raise AppError(403, "FORBIDDEN", "Missing admin header.")
    ip = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "?")).split(",")[0].strip()
    fkey = f"admin:fail:{blind_index(ip)}"
    if int(await kv.get(fkey) or 0) >= MAX_FAILS:
        raise AppError(429, "TOO_MANY_ATTEMPTS", "Too many attempts. Try again in 15 minutes.")
    ok_email = hmac.compare_digest(payload.email.strip().lower().encode(), settings.admin_email.strip().lower().encode())
    ok_pw = hmac.compare_digest(payload.password.encode(), settings.admin_password.encode())
    if not (ok_email and ok_pw):
        n = await kv.incr(fkey)
        if n == 1:
            await kv.expire(fkey, 15 * 60)
        log.warning("Admin login failed from %s", ip)
        raise AppError(401, "INVALID_CREDENTIALS", "Wrong email or password.")
    await kv.delete(fkey)
    token = secrets.token_urlsafe(32)
    await kv.set(_skey(token), "1", ex=SESSION_TTL)
    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    response.set_cookie(COOKIE, token, max_age=SESSION_TTL, httponly=True, secure=secure, samesite="strict",
                        path=f"/{ADMIN_PATH}")
    log.info("Admin logged in from %s", ip)
    return {"ok": True}


@router.post("/api/logout")
async def logout(request: Request, response: Response, _: None = Depends(require_admin)):
    token = request.cookies.get(COOKIE)
    if token:
        await kv.delete(_skey(token))
    response.delete_cookie(COOKIE, path=f"/{ADMIN_PATH}")
    return {"ok": True}


@router.get("/api/me")
async def me(_: None = Depends(require_admin)):
    return {"ok": True, "email": settings.admin_email}


# --------------------------------------------------------------------------
# Stats for the dashboard
# --------------------------------------------------------------------------
async def _daily(db: AsyncSession, table: str, col: str, days: int) -> list[dict]:
    since = _now() - timedelta(days=days)
    pipeline = [
        {"$match": {col: {"$gte": since}}},
        {"$group": {"_id": {"$dateToString": {"format": "%Y-%m-%d", "date": f"${col}"}}, "n": {"$sum": 1}}},
    ]
    rows = await (await collection(table).aggregate(pipeline)).to_list(None)
    got = {datetime.strptime(r["_id"], "%Y-%m-%d").date(): int(r["n"]) for r in rows}
    start = (_now() - timedelta(days=days - 1)).date()
    return [{"t": (start + timedelta(days=i)).isoformat(), "v": got.get(start + timedelta(days=i), 0)} for i in range(days)]


@router.get("/api/stats")
async def stats(days: int = Query(default=30, ge=7, le=90), db: AsyncSession = Depends(get_db),
                _: None = Depends(require_admin)):
    from src.modules.admin import traffic

    await traffic.flush()  # include the last minute
    now = _now()
    count = lambda q: db.execute(q)  # noqa: E731
    total = (await count(select(func.count()).select_from(User))).scalar()
    complete = (await count(select(func.count()).select_from(User).where(User.profile_complete.is_(True)))).scalar()
    active_24h = (await count(select(func.count()).select_from(User).where(User.last_active_at >= now - timedelta(days=1)))).scalar()
    active_7d = (await count(select(func.count()).select_from(User).where(User.last_active_at >= now - timedelta(days=7)))).scalar()
    messages = (await count(select(func.count()).select_from(ChatMessage))).scalar()
    matches = (await count(select(func.count()).select_from(Match))).scalar()
    likes = (await count(select(func.count()).select_from(ProfileLike).where(ProfileLike.decision != SwipeDecision.PASS))).scalar()
    revenue = (await count(select(func.coalesce(func.sum(Payment.amount_paise), 0)).where(Payment.status == PaymentStatus.PAID))).scalar()
    docs = await collection("traffic_hourly").find({"hour": {"$gte": now - timedelta(hours=48)}}).sort("hour", 1).to_list(None)
    hours = [(d["hour"], d["kind"], d.get("count", 0)) for d in docs]
    by_hour: dict[str, dict] = {}
    start = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=47)
    for i in range(48):
        h = (start + timedelta(hours=i)).isoformat()
        by_hour[h] = {"t": h, "page": 0, "api": 0, "ws": 0, "error": 0}
    for h, kind, n in hours:
        key = h.astimezone(timezone.utc).isoformat()
        if key in by_hour:
            by_hour[key][kind] = int(n)
    return {
        "totals": {"users": total, "complete": complete, "active_24h": active_24h, "active_7d": active_7d,
                   "messages": messages, "matches": matches, "likes": likes, "revenue_inr": int(revenue) // 100},
        "daily": {
            "signups": await _daily(db, "users", "created_at", days),
            "messages": await _daily(db, "chat_messages", "created_at", days),
            "likes": await _daily(db, "profile_likes", "created_at", days),
            "matches": await _daily(db, "matches", "created_at", days),
        },
        "hourly": list(by_hour.values()),
    }


# --------------------------------------------------------------------------
# Users
# --------------------------------------------------------------------------
FILTERS = {
    "all": None,
    "active": lambda: User.last_active_at >= _now() - timedelta(days=7),
    "complete": lambda: User.profile_complete.is_(True),
    "incomplete": lambda: User.profile_complete.is_(False),
    "paused": lambda: User.is_paused.is_(True),
}


def _row(u: User) -> dict:
    fv = u.face_verification
    sub = u.subscription
    return {
        "id": u.id, "display_name": u.display_name, "email": u.email, "phone": u.phone,
        "gender": u.gender, "interested_in": u.interested_in, "age": age_of(u.date_of_birth), "city": u.city,
        "photo": photo_url(u.profile_photo_key), "profile_complete": u.profile_complete, "is_paused": u.is_paused,
        "selfie": fv.verification_status.value if fv else None,
        "plan": (sub.plan_code if sub and sub.status and sub.status.value == "ACTIVE" else None) if sub else None,
        "has_password": bool(u.password_hash),
        "created_at": u.created_at, "last_active_at": u.last_active_at,
    }


async def _matching_users(db: AsyncSession, filter_: str, q: str | None) -> list[User]:
    stmt = select(User).order_by(User.created_at.desc()).limit(5000)
    cond = FILTERS.get(filter_)
    if cond is not None:
        stmt = stmt.where(cond())
    users = [u for u in (await db.execute(stmt)).scalars().all() if u.id not in _pending_delete]
    if q:
        needle = q.strip().lower()
        users = [u for u in users if any(needle in (v or "").lower() for v in
                                         (u.display_name, u.email, u.phone, u.city, u.id))]
    return users


@router.get("/api/users")
async def list_users(
    q: str | None = Query(default=None, max_length=100), filter: str = Query(default="all"),
    page: int = Query(default=1, ge=1), size: int = Query(default=50, ge=10, le=200),
    db: AsyncSession = Depends(get_db), _: None = Depends(require_admin),
):
    if filter not in FILTERS:
        raise ValidationFailedError("Unknown filter.")
    users = await _matching_users(db, filter, q)
    chunk = users[(page - 1) * size: page * size]
    return {"total": len(users), "page": page, "size": size, "items": [_row(u) for u in chunk]}


@router.get("/api/users/{user_id}")
async def user_detail(user_id: str, db: AsyncSession = Depends(get_db), _: None = Depends(require_admin)):
    u = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if u is None:
        raise NotFoundError("User not found.")
    msgs = (await db.execute(select(func.count()).select_from(ChatMessage).where(ChatMessage.sender_id == u.id))).scalar()
    mts = (await db.execute(select(func.count()).select_from(Match).where(
        or_(Match.user_a_id == u.id, Match.user_b_id == u.id)))).scalar()
    likes_in = (await db.execute(select(func.count()).select_from(ProfileLike).where(
        ProfileLike.to_user_id == u.id, ProfileLike.decision != SwipeDecision.PASS))).scalar()
    return {
        **_row(u),
        "bio": u.bio, "date_of_birth": u.date_of_birth, "language": u.language, "height_cm": u.height_cm,
        "work_title": u.work_title, "work_company": u.work_company, "state": u.state,
        "preferred_min_age": u.preferred_min_age, "preferred_max_age": u.preferred_max_age,
        "max_distance_km": u.max_distance_km, "has_location": u.latitude is not None,
        "photos": [p for p in (photo_url(k) for k in (u.profile_photo_key, u.photo_key_2, u.photo_key_3, u.photo_key_4, u.photo_key_5)) if p],
        "counts": {"messages_sent": msgs, "matches": mts, "likes_received": likes_in},
    }


class UserEditIn(BaseModel):
    display_name: str | None = Field(default=None, max_length=100)
    email: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=20)
    bio: str | None = Field(default=None, max_length=1000)
    gender: str | None = Field(default=None, max_length=20)
    interested_in: str | None = Field(default=None, max_length=20)
    date_of_birth: str | None = Field(default=None, max_length=10)
    city: str | None = Field(default=None, max_length=100)
    preferred_min_age: int | None = Field(default=None, ge=18, le=100)
    preferred_max_age: int | None = Field(default=None, ge=18, le=100)
    max_distance_km: int | None = Field(default=None, ge=1, le=20000)
    is_paused: bool | None = None
    profile_complete: bool | None = None


@router.patch("/api/users/{user_id}")
async def edit_user(user_id: str, payload: UserEditIn, db: AsyncSession = Depends(get_db),
                    _: None = Depends(require_admin)):
    from src.core.security import is_valid_email, normalize_email, normalize_phone

    u = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if u is None:
        raise NotFoundError("User not found.")
    data = payload.model_dump(exclude_unset=True)
    if "email" in data and data["email"]:
        email = normalize_email(data.pop("email"))
        if not is_valid_email(email):
            raise ValidationFailedError("That email address isn't valid.")
        taken = (await db.execute(select(User.id).where(User.email_hash == blind_index(email), User.id != u.id))).first()
        if taken:
            raise ValidationFailedError("Another account already uses this email.")
        u.email, u.email_hash = email, blind_index(email)
    if "phone" in data and data["phone"]:
        phone = normalize_phone(data.pop("phone"))
        taken = (await db.execute(select(User.id).where(User.phone_hash == blind_index(phone), User.id != u.id))).first()
        if taken:
            raise ValidationFailedError("Another account already uses this phone number.")
        u.phone, u.phone_hash = phone, blind_index(phone)
    if data.get("interested_in") not in (None, "MEN", "WOMEN", "EVERYONE"):
        raise ValidationFailedError("interested_in must be MEN, WOMEN or EVERYONE.")
    for field, value in data.items():
        if field in ("email", "phone"):
            continue
        setattr(u, field, (value.strip() or None) if isinstance(value, str) else value)
    await db.commit()
    log.info("Admin edited user %s: %s", u.id[:8], sorted(payload.model_dump(exclude_unset=True)))
    return {"message": "Saved.", "user": _row(u)}


_pending_delete: set[str] = set()  # deleted by admin, database cleanup still running


async def _delete_ids(db: AsyncSession, ids: list[str]) -> int:
    from src.modules.profiles.service import delete_account

    deleted = 0
    for uid in ids:
        u = (await db.execute(select(User).where(User.id == uid))).scalar_one_or_none()
        if u is None:
            continue
        try:
            await delete_account(db, u)
            deleted += 1
        except Exception as exc:  # noqa: BLE001 - keep going, report the count
            await db.rollback()
            log.error("Admin delete failed for %s: %s", uid[:8], type(exc).__name__)
    return deleted


async def _delete_in_background(ids: list[str]) -> None:
    from src.core import cache
    from src.database.session import AsyncSessionLocal

    try:
        async with AsyncSessionLocal() as db:
            n = await _delete_ids(db, ids)
        log.warning("Admin delete finished in the database: %d of %d users", n, len(ids))
    finally:
        for uid in ids:
            _pending_delete.discard(uid)
            cache.deletion_finished(uid)


async def _start_delete(ids: list[str]) -> int:
    """Instant part first (cache + block), then the database in the background."""
    from src.core import cache
    from src.modules.notifications.service import fire_and_forget

    ids = [i for i in dict.fromkeys(ids) if i not in _pending_delete]
    for uid in ids:
        _pending_delete.add(uid)
        await cache.forget_deleted_user(uid)  # Redis / memory: gone right now
    if ids:
        fire_and_forget(_delete_in_background(ids))
    return len(ids)


@router.delete("/api/users/{user_id}")
async def delete_user(user_id: str, db: AsyncSession = Depends(get_db), _: None = Depends(require_admin)):
    exists = (await db.execute(select(User.id).where(User.id == user_id))).first()
    if not exists or user_id in _pending_delete:
        raise NotFoundError("User not found.")
    n = await _start_delete([user_id])
    log.warning("Admin deleted user %s", user_id[:8])
    return {"deleted": n, "message": "User deleted. Their remaining data is being removed in the background."}


class BatchDeleteIn(BaseModel):
    ids: list[str] | None = Field(default=None, max_length=500)
    filter: str | None = None   # delete EVERYONE matching filter + q ...
    q: str | None = None
    confirm: str | None = None  # ... only with confirm == "DELETE ALL"


@router.post("/api/users/batch-delete")
async def batch_delete(payload: BatchDeleteIn, db: AsyncSession = Depends(get_db), _: None = Depends(require_admin)):
    if payload.ids:
        ids = list(dict.fromkeys(payload.ids))
    elif payload.filter is not None:
        if payload.confirm != "DELETE ALL":
            raise ValidationFailedError('Type DELETE ALL to confirm deleting every matching user.')
        if payload.filter not in FILTERS:
            raise ValidationFailedError("Unknown filter.")
        ids = [u.id for u in await _matching_users(db, payload.filter, payload.q)]
    else:
        raise ValidationFailedError("Select at least one user.")
    existing = set((await db.execute(select(User.id).where(User.id.in_(ids)))).scalars()) if ids else set()
    n = await _start_delete([i for i in ids if i in existing])
    log.warning("Admin batch-deleted %d users", n)
    return {"deleted": n, "message": f"Deleted {n} user{'s' if n != 1 else ''}. Their remaining data is being removed in the background."}
