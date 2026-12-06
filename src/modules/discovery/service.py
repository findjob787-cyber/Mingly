"""
Discovery: swipe deck, likes / super likes / passes, rewind, "who liked
you", profile detail, matches list, unmatch, block and report.

Ranking uses modules/discovery/scoring.py (hard both-way filters +
0-100 compatibility), then small boosts for people who already liked you,
verified profiles and recently active people.
"""
from datetime import datetime, timedelta, timezone

from src.database.orm import and_, delete, func, or_, select, update
from src.database.orm import IntegrityError
from src.database.orm import AsyncSession

from src.config import get_settings
from src.core.encryption import decrypt_text
from src.core.exceptions import AppError, NotFoundError, ValidationFailedError
from src.database.models import (
    Block,
    ChatMessage,
    Connection,
    Match,
    ProfileLike,
    Report,
    ReportReason,
    SubscriptionStatus,
    SwipeDecision,
    User,
)
from src.database.kv import kv
from src.modules.media.service import photo_url, photo_urls
from src.modules.discovery.scoring import age_in_range, age_of, compatibility, distance_km, eligible, within_distance
from src.modules.notifications import service as notify
from src.core.exceptions import SubscriptionRequiredError
from src.modules.subscriptions import service as plans

settings = get_settings()

LIKE_DECISIONS = (SwipeDecision.LIKE, SwipeDecision.SUPER_LIKE)
AGE_TOLERANCE = 0.2  # also show people whose age is within 20% of your range


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def match_pair(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a < b else (b, a)


def hidden_ids(user_id: str):
    """Users hidden from user_id: blocked in either direction."""
    return select(Block.blocked_id).where(Block.blocker_id == user_id).union(
        select(Block.blocker_id).where(Block.blocked_id == user_id)
    )


def _is_verified(u: User) -> bool:
    return bool(u.face_verification and u.face_verification.verification_status.value == "VERIFIED")


def _activity_label(u: User) -> str | None:
    from src.core.cache import buffered_last_active

    last = _aware(buffered_last_active(u.id) or u.last_active_at)
    if last is None:
        return None
    delta = _now() - last
    if delta < timedelta(minutes=15):
        return "Active now"
    if delta < timedelta(hours=24):
        return "Active today"
    if delta < timedelta(days=7):
        return "Active this week"
    return None


def _call_preview(msg) -> str:
    from src.modules.chat.service import call_details, call_label

    return ("📞 " if (call_details(msg) or {}).get("media") == "audio" else "📹 ") + call_label(call_details(msg))


def to_card(viewer: User, u: User, *, with_score: bool = True) -> dict:
    from src.modules.matching.service import (
        _INTEREST_LABELS,
        _VALUE_QUALITY_LABELS,
        custom_interests_of,
        education_label,
        intention_label,
    )

    pct, reasons = compatibility(viewer, u) if with_score else (None, [])
    dist = distance_km(viewer, u) if u.show_distance else None
    mp = u.matching_profile
    return {
        "id": u.id,
        "display_name": u.display_name,
        "age": age_of(u.date_of_birth),
        "gender": u.gender,
        "bio": u.bio,
        "photos": photo_urls(u.profile_photo_key, u.photo_key_2, u.photo_key_3, u.photo_key_4, u.photo_key_5),
        "profile_photo_key": photo_url(u.profile_photo_key),
        "face_verified": _is_verified(u),
        # Live camera selfie taken (verified, or waiting for review) - shown as a badge.
        "live_selfie": bool(u.face_verification and u.face_verification.verification_status.value in ("VERIFIED", "MANUAL_REVIEW")),
        "language": u.language,
        "height_cm": u.height_cm,
        "city": u.city,
        "state": u.state,
        "distance_km": round(dist) if dist is not None else None,
        "work": " at ".join(x for x in (u.work_title, u.work_company) if x) or None,
        "education": education_label(u),
        "intention": intention_label(mp),
        "interests": [_INTEREST_LABELS.get(i.interest, str(i.interest)) for i in u.interests] + custom_interests_of(mp),
        "values": [_VALUE_QUALITY_LABELS.get(v.quality, str(v.quality)) for v in u.value_qualities],
        "activity": _activity_label(u),
        "compatibility": pct,
        "reasons": reasons,
    }


# --------------------------------------------------------------------------
# Deck  (global: everyone eligible stays in Discover; only matched and
# blocked people leave it. People you already liked show a "Liked - pending"
# status, people you passed come last.)
# --------------------------------------------------------------------------
def matched_ids_query(user_id: str):
    return select(Match.user_b_id).where(Match.user_a_id == user_id).union(
        select(Match.user_a_id).where(Match.user_b_id == user_id)
    )


async def _my_decisions(db: AsyncSession, user_id: str) -> dict[str, SwipeDecision]:
    rows = await db.execute(
        select(ProfileLike.to_user_id, ProfileLike.decision).where(ProfileLike.from_user_id == user_id)
    )
    return {to_id: decision for to_id, decision in rows.all()}


def _status_for(decision: SwipeDecision | None) -> str | None:
    if decision == SwipeDecision.SUPER_LIKE:
        return "SUPER_LIKED"
    if decision == SwipeDecision.LIKE:
        return "LIKED"
    if decision == SwipeDecision.PASS:
        return "PASSED"
    return None


_GROUP = {None: 0, "LIKED": 1, "SUPER_LIKED": 1, "PASSED": 2}


def _locked_card(card: dict) -> dict:
    """What a free user sees for a profile beyond today's free ones: enough
    to be curious, nothing identifying (no photos, name, bio)."""
    name = card.get("display_name") or "?"
    return {
        "id": card["id"], "locked": True, "initial": name[:1].upper(), "age": card.get("age"),
        "distance_km": card.get("distance_km"), "city": card.get("city"),
        "compatibility": card.get("compatibility"), "my_status": card.get("my_status"),
        "liked_you": card.get("liked_you"), "photos": [], "interests_count": len(card.get("interests") or []),
    }


def _matches_query(card: dict, q: str) -> bool:
    hay = " ".join(str(x) for x in (
        card.get("display_name"), card.get("city"), card.get("state"), card.get("work"), card.get("education"),
        card.get("intention"), " ".join(card.get("interests") or []),
    ) if x).lower()
    return all(word in hay for word in q.lower().split())


async def get_deck(
    db: AsyncSession, user: User, limit: int = 20, offset: int = 0, focus: str | None = None,
    sort: str = "best", q: str | None = None,
) -> dict:
    """Discover feed. Nobody is ever removed from it: liking, super liking or
    matching only changes the badge on their card. Only blocked and paused
    people (and incomplete profiles) are left out.

    Ordering: people inside your age range and distance first; then people
    whose age is within 20% of your range ("close to your range"); then
    people further away."""
    result = await db.execute(
        select(User)
        .where(
            User.id != user.id,
            *([] if settings.discovery_show_incomplete else [User.profile_complete.is_(True)]),
            User.is_paused.is_(False),
            User.id.not_in(hidden_ids(user.id)),
        )
        .order_by(User.last_active_at.desc().nulls_last(), User.created_at.desc())
        .limit(800)
    )
    expand = settings.discovery_expand_distance
    candidates = [
        c for c in result.scalars().all()
        if eligible(user, c, check_distance=not expand, mutual_age=False, age_tolerance=AGE_TOLERANCE)
    ]
    mine = await _my_decisions(db, user.id)
    liked_me = set((await db.execute(
        select(ProfileLike.from_user_id).where(ProfileLike.to_user_id == user.id, ProfileLike.decision.in_(LIKE_DECISIONS))
    )).scalars())
    matches = {}
    for m in (await db.execute(select(Match).where(or_(Match.user_a_id == user.id, Match.user_b_id == user.id)))).scalars():
        matches[m.user_b_id if m.user_a_id == user.id else m.user_a_id] = m.id

    ranked = []
    for c in candidates:
        card = to_card(user, c)
        if not card["photos"] and not settings.discovery_show_incomplete:
            continue  # profiles without a photo are never shown in Discover
        if q and not _matches_query(card, q):
            continue
        card["my_status"] = "MATCHED" if c.id in matches else _status_for(mine.get(c.id))
        card["match_id"] = matches.get(c.id)
        card["liked_you"] = c.id in liked_me
        card["outside_distance"] = not within_distance(user, c)
        card["near_age"] = not age_in_range(user, c)  # within 20% of the range, not inside it
        tier = (1 if card["near_age"] else 0) + (2 if card["outside_distance"] else 0)
        boost = (8 if card["liked_you"] else 0) + (3 if card["face_verified"] else 0) + (3 if card["activity"] else 0)             + (4 if card["photos"] else 0)
        if sort == "nearby":
            raw = distance_km(user, c)
            ranked.append((card["near_age"], raw if raw is not None else 10**6, card))
        else:
            ranked.append((tier, -(card["compatibility"] + boost), card))
    ranked.sort(key=lambda t: (t[0], t[1]))
    ordered = [card for *_, card in ranked]

    # Free plan: the first N profiles of the day are fully visible (and stay
    # visible all day); everyone else is shown blurred with an unlock prompt.
    if not plans.is_plus(user):
        unlocked = await plans.unlocked_today(user.id)
        budget = settings.free_unlocked_profiles_per_day - len(unlocked)
        newly = []
        for i, card in enumerate(ordered):
            if card["id"] in unlocked or card["liked_you"] or card["match_id"]:
                continue
            if budget > 0:
                newly.append(card["id"]); unlocked.add(card["id"]); budget -= 1
            else:
                ordered[i] = _locked_card(card)
        await plans.add_unlocked(user.id, newly)

    page = ordered[offset: offset + limit]
    if focus and offset == 0:
        found = next((c for c in ordered if c["id"] == focus), None)
        if found is not None:
            page = [found] + [c for c in page if c["id"] != focus]
    return {
        "cards": page,
        "next_offset": offset + limit if offset + limit < len(ordered) else None,
        "total": len(ordered),
        "plus": plans.is_plus(user),
        "free_unlocks_per_day": settings.free_unlocked_profiles_per_day,
        "age_range": [user.preferred_min_age, user.preferred_max_age],
    }


# --------------------------------------------------------------------------
# Swipe / super like / rewind
# --------------------------------------------------------------------------
def _is_subscribed(user: User) -> bool:
    sub = user.subscription
    return bool(sub and sub.status == SubscriptionStatus.ACTIVE)


async def super_likes_left(user: User) -> int:
    return plans.super_like_balance(user)


async def swipe(db: AsyncSession, user: User, target_user_id: str, decision_raw: str) -> dict:
    """Like / super like / pass. Idempotent: responding again to the same
    person updates your answer (e.g. Decline a like, or upgrade to a Super
    Like) instead of failing. The like notification is written in the SAME
    transaction as the like, so it can never be lost."""
    if target_user_id == user.id:
        raise ValidationFailedError("You can't like your own profile.")
    try:
        decision = SwipeDecision(decision_raw.upper())
    except ValueError as exc:
        raise ValidationFailedError("Please choose like, super like or pass.") from exc

    target = (
        await db.execute(select(User).where(User.id == target_user_id, User.id.not_in(hidden_ids(user.id))))
    ).scalar_one_or_none()
    if target is None:
        raise NotFoundError("This profile is no longer available.")
    name = target.display_name or "them"

    a, b = match_pair(user.id, target_user_id)
    match = (await db.execute(select(Match).where(Match.user_a_id == a, Match.user_b_id == b))).scalar_one_or_none()
    if match is not None:
        return {"matched": True, "match_id": match.id, "status": "MATCHED",
                "message": f"You and {name} are already matched.",
                "other": {"display_name": target.display_name, "profile_photo_key": photo_url(target.profile_photo_key)}}

    existing = (
        await db.execute(
            select(ProfileLike).where(ProfileLike.from_user_id == user.id, ProfileLike.to_user_id == target_user_id)
        )
    ).scalar_one_or_none()
    previous = existing.decision if existing else None

    if previous == decision:
        if decision == SwipeDecision.PASS:
            return {"matched": False, "status": "PASSED", "message": "Passed."}
        return {"matched": False, "status": _status_for(decision),
                "message": f"You already liked {name}. Waiting for them to like you back.",
                "super_likes_left": await super_likes_left(user)}

    # Free plan rules: liking needs an active trial or Plus, and only the
    # profiles unlocked today (or people who already liked you) can be liked.
    if decision in LIKE_DECISIONS and not plans.is_plus(user):
        if plans.plan_state(user) == "EXPIRED":
            raise SubscriptionRequiredError("Your free trial has ended. Upgrade to Mingly Plus to keep liking people.")
        they_like_me = (
            await db.execute(select(ProfileLike.id).where(
                ProfileLike.from_user_id == target_user_id, ProfileLike.to_user_id == user.id,
                ProfileLike.decision.in_(LIKE_DECISIONS)))
        ).first() is not None
        if not they_like_me and target_user_id not in await plans.unlocked_today(user.id):
            raise SubscriptionRequiredError("This profile is locked on the free plan. Upgrade to Mingly Plus to see and like everyone.")

    if decision == SwipeDecision.SUPER_LIKE:
        await plans.consume_super_like(db, user)

    if existing is None:
        db.add(ProfileLike(from_user_id=user.id, to_user_id=target_user_id, decision=decision))
    else:
        existing.decision = decision

    reverse = (
        await db.execute(
            select(ProfileLike).where(
                ProfileLike.from_user_id == target_user_id,
                ProfileLike.to_user_id == user.id,
                ProfileLike.decision.in_(LIKE_DECISIONS),
            )
        )
    ).scalar_one_or_none()

    is_like = decision in LIKE_DECISIONS
    newly_liked = is_like and (previous not in LIKE_DECISIONS or decision == SwipeDecision.SUPER_LIKE)
    send_like_email = False
    if is_like and reverse is None and newly_liked:
        notify.add_like_notification(db, user, target, super_like=decision == SwipeDecision.SUPER_LIKE)
        send_like_email = True

    try:
        await db.commit()
    except IntegrityError:  # double tap raced with itself - the first one won
        await db.rollback()
        return {"matched": False, "status": _status_for(decision), "message": "Done."}

    if not is_like:
        msg = "Like withdrawn." if previous in LIKE_DECISIONS else "Passed."
        if reverse is not None:
            msg = f"Declined. {name} won't be notified."
        return {"matched": False, "status": "PASSED", "message": msg}

    if send_like_email:
        notify.fire_and_forget(notify.email_like(user.id, target_user_id, decision == SwipeDecision.SUPER_LIKE))

    if reverse is None:
        msg = (f"Super Like sent! {name} will know you're really interested."
               if decision == SwipeDecision.SUPER_LIKE else f"Like sent to {name}. Status: pending.")
        return {"matched": False, "status": _status_for(decision), "message": msg,
                "super_likes_left": await super_likes_left(user)}

    match = Match(user_a_id=a, user_b_id=b)
    db.add(match)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        match = (await db.execute(select(Match).where(Match.user_a_id == a, Match.user_b_id == b))).scalar_one()
    else:
        await db.refresh(match)
        notify.fire_and_forget(notify.notify_match(match.id, a, b))

    return {
        "matched": True,
        "status": "MATCHED",
        "match_id": match.id,
        "message": f"It's a match! You and {name} can chat now.",
        "other": {"display_name": target.display_name, "profile_photo_key": photo_url(target.profile_photo_key)},
    }


async def rewind(db: AsyncSession, user: User) -> dict:
    """Undo your most recent PASS from the last 24 hours."""
    last = (
        await db.execute(
            select(ProfileLike)
            .where(
                ProfileLike.from_user_id == user.id,
                ProfileLike.decision == SwipeDecision.PASS,
                ProfileLike.created_at >= _now() - timedelta(hours=24),
            )
            .order_by(ProfileLike.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if last is None:
        raise AppError(404, "NOTHING_TO_REWIND", "There's no recent pass to undo.")
    target = (await db.execute(select(User).where(User.id == last.to_user_id))).scalar_one_or_none()
    await db.delete(last)
    await db.commit()
    if target is None:
        raise NotFoundError("That profile is no longer available.")
    return {"message": f"{target.display_name or 'Profile'} is back in your deck.", "card": to_card(user, target)}


# --------------------------------------------------------------------------
# Likes: received / sent (status PENDING until matched -> moves to Chats)
# and people you blocked (status BLOCKED, can be unblocked).
# --------------------------------------------------------------------------
async def likes_overview(db: AsyncSession, user: User) -> dict:
    matched = matched_ids_query(user.id)
    hidden = hidden_ids(user.id)
    mine = await _my_decisions(db, user.id)

    received_rows = (
        await db.execute(
            select(ProfileLike, User)
            .join(User, User.id == ProfileLike.from_user_id)
            .where(
                ProfileLike.to_user_id == user.id,
                ProfileLike.decision.in_(LIKE_DECISIONS),
                ProfileLike.from_user_id.not_in(matched),
                ProfileLike.from_user_id.not_in(hidden),
            )
            .order_by(ProfileLike.created_at.desc())
        )
    ).all()
    received = [
        {**to_card(user, u), "super_like": like.decision == SwipeDecision.SUPER_LIKE,
         "liked_at": like.created_at, "status": "PENDING"}
        for like, u in received_rows
        if mine.get(u.id) != SwipeDecision.PASS  # declined ones disappear
    ]
    received.sort(key=lambda x: (not x["super_like"]))

    sent_rows = (
        await db.execute(
            select(ProfileLike, User)
            .join(User, User.id == ProfileLike.to_user_id)
            .where(
                ProfileLike.from_user_id == user.id,
                ProfileLike.decision.in_(LIKE_DECISIONS),
                ProfileLike.to_user_id.not_in(matched),
                ProfileLike.to_user_id.not_in(hidden),
            )
            .order_by(ProfileLike.created_at.desc())
        )
    ).all()
    sent = [
        {**to_card(user, u, with_score=False), "super_like": like.decision == SwipeDecision.SUPER_LIKE,
         "liked_at": like.created_at, "status": "PENDING"}
        for like, u in sent_rows
    ]

    blocked_rows = (
        await db.execute(
            select(Block, User).join(User, User.id == Block.blocked_id)
            .where(Block.blocker_id == user.id).order_by(Block.created_at.desc())
        )
    ).all()
    blocked = [
        {"id": u.id, "display_name": u.display_name, "profile_photo_key": photo_url(u.profile_photo_key),
         "photos": photo_urls(u.profile_photo_key), "age": age_of(u.date_of_birth),
         "city": u.city, "blocked_at": blk.created_at, "status": "BLOCKED"}
        for blk, u in blocked_rows
    ]
    return {"received": received, "sent": sent, "blocked": blocked}


async def likes_you(db: AsyncSession, user: User) -> list[dict]:
    return (await likes_overview(db, user))["received"]


async def unblock(db: AsyncSession, user: User, target_id: str) -> dict:
    row = (
        await db.execute(select(Block).where(Block.blocker_id == user.id, Block.blocked_id == target_id))
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("This person isn't blocked.")
    await db.delete(row)
    await db.commit()
    return {"message": "Unblocked. You may see each other in Discover again."}


# --------------------------------------------------------------------------
# Profile detail
# --------------------------------------------------------------------------
async def get_profile(db: AsyncSession, user: User, target_user_id: str) -> dict:
    target = (
        await db.execute(select(User).where(User.id == target_user_id, User.id.not_in(hidden_ids(user.id))))
    ).scalar_one_or_none()
    if target is None:
        raise NotFoundError("This profile is no longer available.")

    liked_row = (
        await db.execute(
            select(ProfileLike).where(
                ProfileLike.from_user_id == target_user_id,
                ProfileLike.to_user_id == user.id,
                ProfileLike.decision.in_(LIKE_DECISIONS),
            )
        )
    ).scalar_one_or_none()
    a, b = match_pair(user.id, target_user_id)
    match = (await db.execute(select(Match).where(Match.user_a_id == a, Match.user_b_id == b))).scalar_one_or_none()

    # Someone who liked you (or matched you) can always be opened - e.g. from
    # a "X liked you" notification - even after the free view limit.
    if (target_user_id != user.id and liked_row is None and match is None and not plans.is_plus(user)
            and target_user_id not in await plans.unlocked_today(user.id)):
        raise SubscriptionRequiredError(
            f"Free members can open {settings.free_unlocked_profiles_per_day} profiles a day. "
            "Upgrade to Mingly Plus to see everyone."
        )

    my_swipe = (
        await db.execute(
            select(ProfileLike.decision).where(
                ProfileLike.from_user_id == user.id, ProfileLike.to_user_id == target_user_id
            )
        )
    ).scalar_one_or_none()

    if match is not None:
        status = "MATCHED"
    elif my_swipe in LIKE_DECISIONS:
        status = "PENDING"           # I liked them, waiting on them
    elif liked_row is not None and my_swipe is None:
        status = "LIKED_YOU"         # waiting on me: accept or decline
    elif my_swipe == SwipeDecision.PASS:
        status = "PASSED"
    else:
        status = None

    card = to_card(user, target)
    connected = (await db.execute(
        select(Connection.id).where(
            or_(and_(Connection.requester_id == user.id, Connection.addressee_id == target_user_id),
                and_(Connection.requester_id == target_user_id, Connection.addressee_id == user.id)),
            Connection.status == "ACCEPTED",
        ).limit(1)
    )).first() is not None
    from src.modules.people.service import contact_details

    return {
        **card,
        "liked_you": liked_row is not None,
        "super_liked_you": bool(liked_row and liked_row.decision == SwipeDecision.SUPER_LIKE),
        "matched": match is not None,
        "match_id": match.id if match else None,
        "my_status": _status_for(my_swipe),
        "status": status,
        "already_swiped": my_swipe is not None,
        **contact_details(target, connected),
    }


# --------------------------------------------------------------------------
# Matches + conversations
# --------------------------------------------------------------------------
async def list_my_matches(db: AsyncSession, user: User) -> list[dict]:
    matches = (
        await db.execute(
            select(Match)
            .where(or_(Match.user_a_id == user.id, Match.user_b_id == user.id))
            .order_by(Match.created_at.desc())
        )
    ).scalars().all()
    if not matches:
        return []

    hidden = set((await db.execute(hidden_ids(user.id))).scalars())
    other_ids = [m.user_b_id if m.user_a_id == user.id else m.user_a_id for m in matches]
    others = {u.id: u for u in (await db.execute(select(User).where(User.id.in_(other_ids)))).scalars()}

    match_ids = [m.id for m in matches]
    # Latest message per match: newest time per match first, then just those messages
    newest = (
        await db.execute(
            select(ChatMessage.match_id, func.max(ChatMessage.created_at).label("mx"))
            .where(ChatMessage.match_id.in_(match_ids))
            .group_by(ChatMessage.match_id)
        )
    ).all()
    latest: dict[str, ChatMessage] = {}
    pairs = [and_(ChatMessage.match_id == mid, ChatMessage.created_at == mx) for mid, mx in newest if mx is not None]
    if pairs:
        for m in (await db.execute(select(ChatMessage).where(or_(*pairs)))).scalars():
            latest.setdefault(m.match_id, m)
    unread = dict(
        (
            await db.execute(
                select(ChatMessage.match_id, func.count())
                .where(
                    ChatMessage.match_id.in_(match_ids),
                    ChatMessage.sender_id != user.id,
                    ChatMessage.read_at.is_(None),
                )
                .group_by(ChatMessage.match_id)
            )
        ).all()
    )

    out = []
    for m, oid in zip(matches, other_ids):
        other = others.get(oid)
        if other is None or oid in hidden:
            continue
        last = latest.get(m.id)
        out.append(
            {
                "match_id": m.id,
                "matched_at": m.created_at,
                "other_user": to_card(user, other, with_score=False),
                "last_message": (
                    {
                        "body": (decrypt_text(last.body_encrypted, aad=m.id.encode())
                                 if (last.kind or "TEXT") == "TEXT"
                                 else _call_preview(last) if last.kind == "CALL"
                                 else ("📷 Photo" if last.kind == "IMAGE" else "📎 File")),
                        "mine": last.sender_id == user.id,
                        "created_at": last.created_at,
                    }
                    if last
                    else None
                ),
                "unread": int(unread.get(m.id, 0)),
            }
        )
    # Conversations with recent activity first; brand-new matches keep match order.
    out.sort(
        key=lambda x: _aware(x["last_message"]["created_at"] if x["last_message"] else x["matched_at"]),
        reverse=True,
    )
    return out


async def _remove_match_between(db: AsyncSession, a_id: str, b_id: str) -> None:
    a, b = match_pair(a_id, b_id)
    match = (await db.execute(select(Match).where(Match.user_a_id == a, Match.user_b_id == b))).scalar_one_or_none()
    if match is not None:
        await db.execute(delete(ChatMessage).where(ChatMessage.match_id == match.id))
        await db.delete(match)
    # Turn both likes into passes so they never re-match / reappear.
    await db.execute(
        update(ProfileLike)
        .where(
            or_(
                and_(ProfileLike.from_user_id == a_id, ProfileLike.to_user_id == b_id),
                and_(ProfileLike.from_user_id == b_id, ProfileLike.to_user_id == a_id),
            )
        )
        .values(decision=SwipeDecision.PASS)
    )


async def unmatch(db: AsyncSession, user: User, match_id: str) -> dict:
    match = (await db.execute(select(Match).where(Match.id == match_id))).scalar_one_or_none()
    if match is None or user.id not in (match.user_a_id, match.user_b_id):
        raise NotFoundError("This match no longer exists.")
    other = match.user_b_id if match.user_a_id == user.id else match.user_a_id
    await _remove_match_between(db, user.id, other)
    await db.commit()
    return {"message": "Unmatched. You won't see each other again."}


async def block(db: AsyncSession, user: User, target_id: str) -> dict:
    if target_id == user.id:
        raise ValidationFailedError("You can't block yourself.")
    exists = (
        await db.execute(select(Block).where(Block.blocker_id == user.id, Block.blocked_id == target_id))
    ).scalar_one_or_none()
    if exists is None:
        db.add(Block(blocker_id=user.id, blocked_id=target_id))
    await _remove_match_between(db, user.id, target_id)
    await db.commit()
    return {"message": "Blocked. They can no longer see you or message you."}


async def report(db: AsyncSession, user: User, target_id: str, reason: str, details: str | None) -> dict:
    try:
        reason_enum = ReportReason(reason.upper())
    except ValueError as exc:
        raise ValidationFailedError("Please choose a reason for the report.") from exc
    target = (await db.execute(select(User.id).where(User.id == target_id))).scalar_one_or_none()
    if target is None:
        raise NotFoundError("This profile is no longer available.")
    db.add(Report(reporter_id=user.id, reported_id=target_id, reason=reason_enum, details=(details or "")[:1000] or None))
    await db.commit()
    await block(db, user, target_id)
    return {"message": "Thanks for keeping Mingly safe. We've received your report and blocked this person."}


async def stats(db: AsyncSession, user: User) -> dict:
    likes = (
        await db.execute(
            select(func.count()).select_from(ProfileLike).where(
                ProfileLike.to_user_id == user.id, ProfileLike.decision.in_(LIKE_DECISIONS)
            )
        )
    ).scalar_one()
    matches = (
        await db.execute(
            select(func.count()).select_from(Match).where(or_(Match.user_a_id == user.id, Match.user_b_id == user.id))
        )
    ).scalar_one()
    return {"likes_received": int(likes), "matches": int(matches), "super_likes_left": await super_likes_left(user)}
