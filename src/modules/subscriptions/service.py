"""
Trial + subscription entitlements.

Rules (see config.py for the actual numbers):
  - Every user gets a Subscription row created at signup with a
    `trial_ends_at` TRIAL_DAYS days out.
  - While subscribed (subscription_ends_at in the future), there are no
    limits at all.
  - While on an unexpired trial but not subscribed, two counters cap usage:
    total distinct profiles viewed, and total distinct chat partners
    messaged. Either limit hit -> SubscriptionRequiredError (the frontend
    shows the paywall popup on that specific error code).
  - Once the trial has expired and the user isn't subscribed, every gated
    action is blocked (not just the parts over a counter).
  - Subscribing never deletes chat history or matches made during the
    trial — it only lifts the limits going forward.
"""
from datetime import datetime, timedelta, timezone

from src.database.orm import func, select
from src.database.orm import AsyncSession

from src.config import get_settings
from src.core.exceptions import SubscriptionRequiredError
from src.database.models import ChatMessage, Subscription, SubscriptionStatus, User
from src.modules.subscriptions.schemas import SubscriptionStatusOut

settings = get_settings()

# Paid plans (30 days each). chat_limit = how many different people you can
# start chatting with during the plan; calls = video calling unlocked.
FREE_CHAT_LIMIT = 1
PLANS = {
    "chat_149": {"code": "chat_149", "name": "Chat · 39", "price": 149, "days": 30, "chat_limit": 39,
                 "calls": False, "super_likes": 50, "badge": None, "rank": 1},
    "chat_299": {"code": "chat_299", "name": "Chat · 91", "price": 299, "days": 30, "chat_limit": 91,
                 "calls": False, "super_likes": 100, "badge": "Most popular", "rank": 2},
    "call_399": {"code": "call_399", "name": "Chat + Calls · 129", "price": 399, "days": 30, "chat_limit": 129,
                 "calls": True, "super_likes": 200, "badge": "Calls unlocked", "rank": 3},
    "call_599": {"code": "call_599", "name": "Chat + Calls · 169", "price": 599, "days": 30, "chat_limit": 169,
                 "calls": True, "super_likes": 300, "badge": "Best value", "rank": 4},
}
for _p in PLANS.values():
    _p["per_month"] = _p["price"]
    _p["features"] = [
        f"Chat with up to {_p['chat_limit']} people",
        "Video & voice calls" if _p["calls"] else "Video calls: 399 plan and above",
        f"{_p['super_likes']} Super Likes",
        "Photos & files in chat, nothing blurred in Discover, see who likes you",
        "Unlimited event chats with organisers" if _p["rank"] >= 2 else "Event chats: 50 messages each",
    ]
# Plans sold before the tiers existed - still honoured for existing buyers.
LEGACY_PLANS = {
    code: {"code": code, "name": name, "chat_limit": 500, "calls": True, "super_likes": sl, "rank": 3}
    for code, name, sl in (("plus_1m", "Plus · 1 month", 100), ("plus_3m", "Plus · 3 months", 200),
                           ("plus_6m", "Plus · 6 months", 500))
}


def plan_by_code(code: str | None) -> dict | None:
    return PLANS.get(code or "") or LEGACY_PLANS.get(code or "")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    """
    Treats a naive datetime as UTC (which is what we always write) so it can
    be compared with _utcnow()'s aware value without raising "can't compare
    offset-naive and offset-aware datetimes". The database layer already
    returns aware datetimes; this guards values built elsewhere.
    """
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


# ==========================================================================
# Setup
# ==========================================================================
async def ensure_subscription(db: AsyncSession, user: User) -> Subscription:
    """Called once at signup (service.py: verify_signup_phone) and lazily
    by anything that needs it, in case an older account predates this
    feature."""
    if user.subscription is not None:
        return user.subscription

    sub = Subscription(
        user_id=user.id,
        status=SubscriptionStatus.TRIAL,
        trial_ends_at=_utcnow() + timedelta(days=settings.trial_days),
    )
    db.add(sub)
    await db.commit()
    await db.refresh(sub)
    user.subscription = sub
    return sub


def _is_subscription_live(sub: Subscription, now: datetime) -> bool:
    return sub.subscription_ends_at is not None and _aware(sub.subscription_ends_at) > now


def _is_trial_live(sub: Subscription, now: datetime) -> bool:
    return _aware(sub.trial_ends_at) > now


def _current_status(sub: Subscription, now: datetime) -> SubscriptionStatus:
    if _is_subscription_live(sub, now):
        return SubscriptionStatus.ACTIVE
    if _is_trial_live(sub, now):
        return SubscriptionStatus.TRIAL
    return SubscriptionStatus.EXPIRED


# ==========================================================================
# Read status
# ==========================================================================
async def get_status(db: AsyncSession, user: User) -> SubscriptionStatusOut:
    sub = await ensure_subscription(db, user)
    now = _utcnow()
    status = _current_status(sub, now)
    promoted = promote_queue(sub, now)
    if status != sub.status or promoted:
        sub.status = status
        await db.commit()

    is_active = status in (SubscriptionStatus.ACTIVE, SubscriptionStatus.TRIAL)
    plan = current_plan(user)
    return SubscriptionStatusOut(
        plan_code=plan["code"] if plan else None,
        plan_name=plan["name"] if plan else "Free",
        calls=bool(plan and plan["calls"]),
        chat_partner_limit=chat_partner_limit(user),
        chat_partners_used=await chat_partners_used(db, user),
        status=status.value,
        is_active=is_active,
        trial_ends_at=sub.trial_ends_at,
        subscription_ends_at=sub.subscription_ends_at,
        plan_ends_at=plan_window(sub, now)[2] if plan else None,
        upcoming=[{"code": i["code"], "name": (plan_by_code(i["code"]) or {}).get("name", i["code"]),
                   "starts_at": i["starts_at"], "ends_at": i["ends_at"]}
                  for i in read_queue(sub) if i["starts_at"] > now],
        profiles_viewed_count=sub.profiles_viewed_count,
        free_profile_view_limit=settings.free_profile_view_limit,
        distinct_chat_partners_count=sub.distinct_chat_partners_count,
        trial_chat_partner_limit=settings.trial_chat_partner_limit,
        price_inr=settings.subscription_price_inr,
        subscription_days=settings.subscription_days,
    )


# ==========================================================================
# Gates — call these from discovery/chat before doing the gated thing
# ==========================================================================
async def require_can_view_profile(db: AsyncSession, user: User, target_user_id: str) -> None:
    sub = await ensure_subscription(db, user)
    now = _utcnow()

    if _is_subscription_live(sub, now):
        return  # unlimited

    if not _is_trial_live(sub, now):
        raise SubscriptionRequiredError(
            "Your free trial has ended. Upgrade to Mingly Plus to keep viewing profiles."
        )

    # Viewing your own profile, or the same profile twice, shouldn't burn
    # the counter — only count genuinely new profiles.
    if target_user_id == user.id:
        return

    if sub.profiles_viewed_count >= settings.free_profile_view_limit:
        raise SubscriptionRequiredError(
            f"You've viewed {settings.free_profile_view_limit} profiles on the free trial. "
            "Upgrade to Mingly Plus for unlimited profile views."
        )

    sub.profiles_viewed_count += 1
    await db.commit()


# --- Plan queue: a second plan starts only when the current one ends ---------
def read_queue(sub: Subscription) -> list[dict]:
    import json

    try:
        items = json.loads(sub.plan_queue or "[]")
    except ValueError:
        return []
    out = []
    for it in items:
        try:
            out.append({"code": it["code"], "starts_at": _aware(datetime.fromisoformat(it["starts_at"])),
                        "ends_at": _aware(datetime.fromisoformat(it["ends_at"]))})
        except (KeyError, TypeError, ValueError):
            continue
    return out


def write_queue(sub: Subscription, items: list[dict]) -> None:
    import json

    sub.plan_queue = json.dumps([{"code": i["code"], "starts_at": i["starts_at"].isoformat(),
                                  "ends_at": i["ends_at"].isoformat()} for i in items]) if items else None


def plan_window(sub: Subscription, now: datetime | None = None) -> tuple[str | None, datetime | None, datetime | None]:
    """(plan code, started at, ends at) of the plan running right now."""
    now = now or _utcnow()
    queue = read_queue(sub)
    for it in queue:
        if it["starts_at"] <= now < it["ends_at"]:
            return it["code"], it["starts_at"], it["ends_at"]
    first_end = queue[0]["starts_at"] if queue else sub.subscription_ends_at
    return sub.plan_code, sub.plan_started_at, first_end


def promote_queue(sub: Subscription, now: datetime | None = None) -> bool:
    """Moves a queued plan whose turn has come into plan_code. True if changed."""
    now = now or _utcnow()
    queue = read_queue(sub)
    started = [i for i in queue if i["starts_at"] <= now]
    if not started:
        return False
    cur = started[-1]
    sub.plan_code, sub.plan_started_at = cur["code"], cur["starts_at"]
    write_queue(sub, [i for i in queue if i["starts_at"] > now])
    return True


def current_plan(user: User) -> dict | None:
    """The live paid plan, or None on the free plan."""
    sub = user.subscription
    if not sub or not _is_subscription_live(sub, _utcnow()):
        return None
    code, _start, _end = plan_window(sub)
    return plan_by_code(code) or LEGACY_PLANS["plus_1m"]


def chat_partner_limit(user: User) -> int:
    plan = current_plan(user)
    return plan["chat_limit"] if plan else FREE_CHAT_LIMIT


def can_call(user: User) -> bool:
    plan = current_plan(user)
    return bool(plan and plan["calls"])


async def chat_partners_used(db: AsyncSession, user: User) -> int:
    """Different conversations this user has started writing in - all time on
    the free plan, since the plan started on a paid plan."""
    plan = current_plan(user)
    since = plan_window(user.subscription)[1] if plan and user.subscription else None
    # first message this user sent in each conversation
    firsts = (
        await db.execute(
            select(ChatMessage.match_id, func.min(ChatMessage.created_at).label("first"))
            .where(ChatMessage.sender_id == user.id)
            .group_by(ChatMessage.match_id)
        )
    ).all()
    return sum(1 for _match_id, first in firsts if since is None or (first is not None and first >= since))


async def require_can_message(db: AsyncSession, user: User, match_id: str) -> None:
    """Free plan: chat with 1 person. Paid plans: 50 / 200 / 500 / 700 people.
    Continuing a conversation you already started is always allowed."""
    await ensure_subscription(db, user)
    existing = await db.execute(
        select(ChatMessage.id).where(ChatMessage.match_id == match_id, ChatMessage.sender_id == user.id).limit(1)
    )
    if existing.scalar_one_or_none() is not None:
        return

    limit = chat_partner_limit(user)
    if await chat_partners_used(db, user) >= limit:
        plan = current_plan(user)
        if plan is None:
            raise SubscriptionRequiredError(
                "On the free plan you can chat with 1 person. Pick a plan from ₹149 to chat with more people."
            )
        raise SubscriptionRequiredError(
            f"You've chatted with {limit} people on your {plan['name']} plan. Upgrade to chat with more."
        )


# ==========================================================================
# Plan helpers used across discovery / chat / calls
# ==========================================================================
def is_plus(user: User) -> bool:
    sub = user.subscription
    return bool(sub and _is_subscription_live(sub, _utcnow()))


def plan_state(user: User) -> str:
    sub = user.subscription
    if sub is None:
        return "TRIAL"
    return _current_status(sub, _utcnow()).value


def require_plus(user: User, message: str) -> None:
    if not is_plus(user):
        raise SubscriptionRequiredError(message)


def super_like_balance(user: User) -> int:
    sub = user.subscription
    if sub is None or sub.super_like_credits is None:
        return settings.free_super_likes
    return max(0, sub.super_like_credits)


async def consume_super_like(db: AsyncSession, user: User) -> int:
    from src.core.exceptions import AppError

    sub = await ensure_subscription(db, user)
    left = super_like_balance(user)
    if left <= 0:
        if is_plus(user):
            raise AppError(429, "SUPER_LIKE_LIMIT", "You've used all your Super Likes. Renew or upgrade your plan to get more.")
        raise SubscriptionRequiredError(
            f"You've used your {settings.free_super_likes} free Super Likes. "
            "Get 100+ more with Mingly Plus."
        )
    sub.super_like_credits = left - 1
    return left - 1


# --- Free Discover: N fully visible profiles per day, the rest blurred ------
def _unlock_key(user_id: str) -> str:
    return f"unlock:{user_id}:{_utcnow():%Y%m%d}"


async def unlocked_today(user_id: str) -> set[str]:
    from src.database.kv import kv

    return set(await kv.smembers(_unlock_key(user_id)))


async def add_unlocked(user_id: str, ids: list[str]) -> None:
    from src.database.kv import kv

    if ids:
        await kv.sadd(_unlock_key(user_id), *ids)
        await kv.expire(_unlock_key(user_id), 60 * 60 * 26)
