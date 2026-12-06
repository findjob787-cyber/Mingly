import asyncio
import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from src.database.orm import select
from src.database.orm import AsyncSession

from src.database.models import User, VerificationStatus
from src.modules.profiles.schemas import LocationUpdateIn, ProfileOut, ProfileUpdateIn

BASE_DIR = Path(__file__).resolve().parent.parent.parent.parent

# Free, keyless reverse-geocoding (OpenStreetMap Nominatim). Usage-policy
# limit is 1 request/second and requires a real User-Agent — fine for a
# one-time call per user at profile setup. Swap for a paid geocoder if you
# need higher volume in production.
NOMINATIM_URL = "https://nominatim.openstreetmap.org/reverse"


def _is_face_verified(user: User) -> bool:
    fv = user.face_verification
    return fv is not None and fv.verification_status == VerificationStatus.VERIFIED


def _is_face_submitted(user: User) -> bool:
    # "Submitted" (VERIFIED or still in MANUAL_REVIEW) is enough to count
    # the profile as complete — MANUAL_REVIEW is a real pending-review
    # state (same as Tinder/Bumble's photo-verification queue), not a
    # fake pass. Only NOT_STARTED/FAILED/REJECTED/PENDING/PROCESSING block
    # completeness. See face_verification/service.py:submit_verification,
    # which sets this same flag right after a selfie is saved.
    fv = user.face_verification
    return fv is not None and fv.verification_status in (
        VerificationStatus.VERIFIED,
        VerificationStatus.MANUAL_REVIEW,
    )


async def update_profile(db: AsyncSession, user: User, payload: ProfileUpdateIn) -> User:
    # Name/email/phone are already set from signup — this step only fills
    # in the rest.
    user.date_of_birth = payload.date_of_birth
    user.gender = payload.gender
    if payload.bio:  # the bio is now its own last onboarding step
        user.bio = payload.bio
    user.language = payload.language
    user.height_cm = payload.height_cm
    user.skin_tone = payload.skin_tone
    if payload.preferred_min_age > payload.preferred_max_age:
        payload.preferred_min_age, payload.preferred_max_age = (
            payload.preferred_max_age,
            payload.preferred_min_age,
        )
    user.preferred_min_age = payload.preferred_min_age
    user.preferred_max_age = payload.preferred_max_age
    # Profile is only "complete" once a selfie has also been submitted —
    # see face_verification/service.py for how verification_status flips,
    # and _is_face_submitted above for what counts. Re-editing bio/DOB
    # later must NOT erase a completeness already earned by a submitted
    # selfie, so this recomputes from current state rather than assuming
    # face verification hasn't happened yet.
    user.profile_complete = _is_face_submitted(user)
    await db.commit()
    await db.refresh(user)
    if user.profile_complete and user.join_announced_at is None:
        # Became visible in Discover just now: tell matching existing users.
        from src.modules.notifications.service import announce_new_user, fire_and_forget

        fire_and_forget(announce_new_user(user.id))
    return user


def _reverse_geocode_sync(lat: float, lng: float) -> dict:
    """
    Blocking call — always run this through asyncio.to_thread (see
    update_location below), never directly on the event loop.
    """
    params = urllib.parse.urlencode({"lat": lat, "lon": lng, "format": "jsonv2"})
    request = urllib.request.Request(
        f"{NOMINATIM_URL}?{params}",
        method="GET",
        headers={"User-Agent": "Mingly/1.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError):
        # Reverse geocoding is a nice-to-have, not a gate — if it fails or
        # times out, we still keep the raw lat/lng the browser gave us.
        return {}


async def _geocode_in_background(user_id: str, lat: float, lng: float) -> None:
    """Background task: fills in city / state / zip without making the
    request wait on a slow third-party lookup."""
    from src.database.session import AsyncSessionLocal

    data = await asyncio.to_thread(_reverse_geocode_sync, lat, lng)
    address = data.get("address") or {}
    if not address:
        return
    async with AsyncSessionLocal() as db:
        u = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if u is None:
            return
        u.city = address.get("city") or address.get("town") or address.get("village") or u.city
        u.state = address.get("state") or u.state
        u.zip_code = address.get("postcode") or u.zip_code
        await db.commit()


async def update_location(db: AsyncSession, user: User, payload: LocationUpdateIn) -> User:
    from src.modules.notifications.service import fire_and_forget

    user.latitude = payload.latitude
    user.longitude = payload.longitude
    await db.commit()
    await db.refresh(user)
    fire_and_forget(_geocode_in_background(user.id, payload.latitude, payload.longitude))
    return user


async def add_gallery_photos(db: AsyncSession, user: User, photos: dict[int, bytes]) -> User:
    """Saves photos into their exact slots: 2-4 = the 3 photos, 5 = the second
    selfie. Slot 1 is the live verification selfie (face_verification/service.py)."""
    for slot, photo_bytes in photos.items():
        if slot not in (2, 3, 4, 5):
            continue
        from src.modules.media.service import save_image

        key = await save_image(db, user.id, photo_bytes, replaces=getattr(user, f"photo_key_{slot}"))
        setattr(user, f"photo_key_{slot}", key)
    await db.commit()
    await db.refresh(user)
    return user


def _words(text: str | None) -> int:
    return len((text or "").split())


def _custom_interests(mp) -> list[str]:
    from src.modules.matching.service import custom_interests_of

    return custom_interests_of(mp)


def profile_completeness(user: User) -> dict:
    """Checklist shown on the profile page: what's left to get better matches."""
    from src.modules.media.service import photo_url, photo_urls

    extra_photos = len(photo_urls(user.photo_key_2, user.photo_key_3, user.photo_key_4))
    selfies = len(photo_urls(user.profile_photo_key, user.photo_key_5))
    mp = user.matching_profile
    tasks = [
        ("selfie", "Take your verification selfie", bool(photo_url(user.profile_photo_key)), "/profile/face", 20, True),
        ("bio", "Write a bio of 20+ words", _words(user.bio) >= 20, "/profile/edit#bio", 15, True),
        ("selfie2", f"Take a second selfie ({selfies}/2)", bool(photo_url(user.photo_key_5)), "/profile/edit#photos", 10, True),
        ("photos", f"Add 3 photos ({extra_photos}/3)", extra_photos >= 3, "/profile/edit#photos", 15, True),
        ("intention", "Tell us what you're looking for", bool(mp and mp.relationship_intention), "/profile/onboarding/0", 15, False),
        ("interests", "Pick 3+ interests", len(user.interests) + len(_custom_interests(mp)) >= 3, "/profile/onboarding/3", 15, False),
        ("work", "Add your work or studies", bool(user.work_title or user.education_level), "/profile/edit#work_title", 5, False),
        ("basics", "Add height and language", bool(user.height_cm and user.language), "/profile/edit#height_cm", 5, False),
        ("location", "Allow location for nearby matches", user.latitude is not None, "#location", 10, False),
    ]
    total = sum(t[4] for t in tasks)
    done = sum(t[4] for t in tasks if t[2])
    return {
        "percent": round(done * 100 / total),
        "pending": sum(1 for t in tasks if not t[2]),
        "tasks": [{"key": k, "label": l, "done": d, "href": h, "required": r} for k, l, d, h, _, r in tasks],
    }


def to_profile_out(user: User) -> ProfileOut:
    from src.modules.media.service import photo_url

    return ProfileOut(
        id=user.id,
        has_password=bool(user.password_hash),
        phone=user.phone,
        email=user.email,
        display_name=user.display_name,
        date_of_birth=user.date_of_birth,
        gender=user.gender,
        bio=user.bio,
        profile_photo_key=photo_url(user.profile_photo_key),
        photo_key_2=photo_url(user.photo_key_2),
        photo_key_3=photo_url(user.photo_key_3),
        photo_key_4=photo_url(user.photo_key_4),
        photo_key_5=photo_url(user.photo_key_5),
        profile_complete=user.profile_complete,
        face_verified=_is_face_verified(user),
        language=user.language,
        height_cm=user.height_cm,
        skin_tone=user.skin_tone,
        preferred_min_age=user.preferred_min_age,
        preferred_max_age=user.preferred_max_age,
        city=user.city,
        state=user.state,
        zip_code=user.zip_code,
        latitude=user.latitude,
        longitude=user.longitude,
        interested_in=user.interested_in,
        work_title=user.work_title,
        work_company=user.work_company,
        education_level=user.education_level,
        max_distance_km=user.max_distance_km or 100,
        is_paused=bool(user.is_paused),
        show_distance=user.show_distance is not False,
        notify_email=user.notify_email is not False,
        notify_sms=user.notify_sms is not False,
        share_contact=user.share_contact is True,
        phone_verified=bool(user.phone_verified),
        email_verified=bool(user.email_verified),
        onboarding_step=user.onboarding_step or 0,
        prompts=[{"question": p.question, "answer": p.answer} for p in user.prompts],
        completeness=profile_completeness(user),
        plan=_plan_info(user),
    )


def _plan_info(user: User) -> dict:
    from src.config import get_settings
    from src.modules.subscriptions import service as plans

    sub = user.subscription
    return {
        "status": plans.plan_state(user),
        "is_plus": plans.is_plus(user),
        "super_likes_left": plans.super_like_balance(user),
        "trial_ends_at": sub.trial_ends_at.isoformat() if sub and sub.trial_ends_at else None,
        "plus_ends_at": sub.subscription_ends_at.isoformat() if sub and sub.subscription_ends_at else None,
        "free_unlocks_per_day": get_settings().free_unlocked_profiles_per_day,
    }


# --------------------------------------------------------------------------
# Edit profile / settings / prompts / delete account
# --------------------------------------------------------------------------
PROMPT_QUESTIONS = [
    "My ideal Sunday looks like...",
    "The way to win me over is...",
    "I'm looking for someone who...",
    "Two truths and a lie...",
    "My most irrational fear...",
    "A green flag I look for...",
    "Our first date should be...",
    "I geek out on...",
    "My simple pleasures...",
    "Dating me is like...",
]


async def edit_profile(db: AsyncSession, user: User, payload) -> User:
    for field, value in payload.model_dump(exclude_unset=True).items():
        if isinstance(value, str):
            value = value.strip() or None
        if field == "display_name" and not value:
            continue
        setattr(user, field, value)
    await db.commit()
    await db.refresh(user)
    return user


async def update_settings(db: AsyncSession, user: User, payload) -> User:
    from src.core.exceptions import ValidationFailedError

    data = payload.model_dump(exclude_unset=True)
    if data.get("interested_in") not in (None, "MEN", "WOMEN", "EVERYONE"):
        raise ValidationFailedError("Please choose Men, Women or Everyone.")
    for field, value in data.items():
        if value is not None:
            setattr(user, field, value)
    if user.preferred_min_age > user.preferred_max_age:
        user.preferred_min_age, user.preferred_max_age = user.preferred_max_age, user.preferred_min_age
    await db.commit()
    await db.refresh(user)
    return user


async def save_prompts(db: AsyncSession, user: User, payload) -> User:
    from src.database.orm import delete

    from src.database.models import UserPrompt

    await db.execute(delete(UserPrompt).where(UserPrompt.user_id == user.id))
    for i, p in enumerate(payload.prompts[:3]):
        db.add(UserPrompt(user_id=user.id, position=i, question=p.question.strip(), answer=p.answer.strip()))
    await db.commit()
    await db.refresh(user, attribute_names=["prompts"])
    return user


async def delete_account(db: AsyncSession, user: User) -> None:
    """Hard delete: every row that references the user, then the user."""
    from src.database.orm import delete, or_, select

    from src.database import models as m

    uid = user.id
    match_ids = select(m.Match.id).where(or_(m.Match.user_a_id == uid, m.Match.user_b_id == uid))
    await db.execute(delete(m.ChatMessage).where(or_(m.ChatMessage.match_id.in_(match_ids), m.ChatMessage.sender_id == uid)))
    await db.execute(delete(m.Match).where(or_(m.Match.user_a_id == uid, m.Match.user_b_id == uid)))
    await db.execute(delete(m.ProfileLike).where(or_(m.ProfileLike.from_user_id == uid, m.ProfileLike.to_user_id == uid)))
    await db.execute(delete(m.Block).where(or_(m.Block.blocker_id == uid, m.Block.blocked_id == uid)))
    await db.execute(delete(m.Report).where(or_(m.Report.reporter_id == uid, m.Report.reported_id == uid)))
    await db.execute(delete(m.Notification).where(or_(m.Notification.user_id == uid, m.Notification.actor_user_id == uid)))
    await db.execute(delete(m.EventParticipant).where(m.EventParticipant.user_id == uid))
    own_events = select(m.Event.id).where(m.Event.creator_id == uid)
    await db.execute(delete(m.EventParticipant).where(m.EventParticipant.event_id.in_(own_events)))
    await db.execute(delete(m.Event).where(m.Event.creator_id == uid))
    await db.execute(delete(m.TravelPlan).where(m.TravelPlan.user_id == uid))
    await db.execute(delete(m.Vehicle).where(m.Vehicle.user_id == uid))
    await db.execute(delete(m.Payment).where(m.Payment.user_id == uid))
    await db.execute(delete(m.CompanionMessage).where(m.CompanionMessage.user_id == uid))
    await db.execute(delete(m.Connection).where(or_(m.Connection.requester_id == uid, m.Connection.addressee_id == uid)))
    await db.execute(delete(m.Media).where(m.Media.owner_id == uid))
    await db.delete(user)
    await db.commit()
    for folder, name in (("selfies", f"{uid}.jpg"), ("gallery", f"{uid}_2.jpg"), ("gallery", f"{uid}_3.jpg"),
                         ("gallery", f"{uid}_4.jpg")):
        path = BASE_DIR / "static" / "uploads" / folder / name
        if path.exists():
            path.unlink()
    from src.core import cache, sessions

    await sessions.destroy_all(uid)
    await cache.invalidate_user(uid)
