from datetime import datetime, timezone

from src.database.orm import AsyncSession, func, select

from src.config import get_settings
from src.core.encryption import decrypt_text, encrypt_text
from src.core.exceptions import AppError, NotFoundError, SubscriptionRequiredError, ValidationFailedError
from src.database.models import Block, Event, EventMessage, EventParticipant, EventType, NotificationKind, User
from src.modules.discovery.scoring import age_of
from src.modules.events.schemas import (
    EventCreateIn, EventDetailOut, EventMessageOut, EventOut, EventPerson, EventThreadOut,
)
from src.modules.events.types import LABELS
from src.modules.media.service import photo_url

settings = get_settings()

PENDING, APPROVED, DECLINED = "PENDING", "APPROVED", "DECLINED"


def _status(p: EventParticipant) -> str:
    return p.status or APPROVED   # rows from before join requests existed


def _mine(event: Event, user_id: str) -> EventParticipant | None:
    return next((p for p in event.participants if p.user_id == user_id), None)


def my_status(event: Event, user_id: str) -> str | None:
    if event.creator_id == user_id:
        return "HOST"
    p = _mine(event, user_id)
    return _status(p) if p else None


def can_see_place(event: Event, user_id: str) -> bool:
    """The exact spot (map, directions) is for the host and people who asked to join."""
    return my_status(event, user_id) in ("HOST", PENDING, APPROVED)


def _to_out(event: Event, user_id: str) -> EventOut:
    st = my_status(event, user_id)
    see = can_see_place(event, user_id)
    approved = [p for p in event.participants if _status(p) == APPROVED]
    return EventOut(
        id=event.id,
        creator_id=event.creator_id,
        creator_name=event.creator.display_name if event.creator else None,
        creator_photo=photo_url(event.creator.profile_photo_key) if event.creator else None,
        is_host=st == "HOST",
        event_type=event.event_type.value,
        type_label=event.custom_type or LABELS.get(event.event_type.value, event.event_type.value.title()),
        title=event.title,
        description=event.description,
        location=event.location,
        event_at=event.event_at,
        participant_count=len(approved),
        joined=st in ("HOST", APPROVED),
        my_status=st,
        pending_count=sum(1 for p in event.participants if _status(p) == PENDING) if st == "HOST" else 0,
        has_map=see and event.latitude is not None,
        place_address=event.place_address if see else None,
        latitude=event.latitude if see else None,
        longitude=event.longitude if see else None,
    )


async def _load(db: AsyncSession, event_id: str) -> Event:
    event = (await db.execute(select(Event).where(Event.id == event_id))).scalar_one_or_none()
    if event is None:
        raise NotFoundError("This event is no longer available.")
    await db.refresh(event)  # fresh participants (the session may hold an older copy)
    return event


async def create_event(db: AsyncSession, user: User, payload: EventCreateIn) -> EventOut:
    try:
        event_type = EventType(payload.event_type.upper())
    except ValueError as exc:
        raise ValidationFailedError("Please choose an event type from the list.") from exc
    custom = None
    if event_type == EventType.OTHER:
        typed = (payload.custom_type or "").strip()
        if len(typed) < 2:
            raise ValidationFailedError("Please write what kind of event it is.")
        from src.modules.ai.service import autocorrect_label

        custom = await autocorrect_label(typed)
    if (payload.latitude is None) != (payload.longitude is None):
        raise ValidationFailedError("Please pick the location again from the suggestions.")

    event = Event(
        creator_id=user.id, event_type=event_type, custom_type=custom, title=payload.title.strip(),
        description=payload.description, location=(payload.location or "").strip() or None,
        place_address=payload.place_address, latitude=payload.latitude, longitude=payload.longitude,
        event_at=payload.event_at,
    )
    db.add(event)
    await db.commit()
    # The host is going to their own event.
    db.add(EventParticipant(event_id=event.id, user_id=user.id, status=APPROVED))
    await db.commit()
    return _to_out(await _load(db, event.id), user.id)


async def list_upcoming(db: AsyncSession, user: User, limit: int = 50) -> list[EventOut]:
    now = datetime.now(timezone.utc)
    result = await db.execute(select(Event).where(Event.event_at >= now).order_by(Event.event_at.asc()).limit(limit))
    return [_to_out(e, user.id) for e in result.scalars().all()]


async def list_mine(db: AsyncSession, user: User) -> list[EventOut]:
    ids = (await db.execute(select(EventParticipant.event_id).where(EventParticipant.user_id == user.id))).scalars().all()
    events = (await db.execute(select(Event).where(Event.id.in_(list(ids))).order_by(Event.event_at.asc()))).scalars().all() if ids else []
    return [_to_out(e, user.id) for e in events if my_status(e, user.id) in ("HOST", APPROVED, PENDING)]


async def get_event(db: AsyncSession, user: User, event_id: str) -> EventDetailOut:
    event = await _load(db, event_id)
    hidden = set((await db.execute(
        select(Block.blocked_id).where(Block.blocker_id == user.id).union(
            select(Block.blocker_id).where(Block.blocked_id == user.id))
    )).scalars())
    host = event.creator_id == user.id
    rows = [p for p in event.participants if p.user_id not in hidden and (_status(p) == APPROVED or (host and _status(p) == PENDING))]
    ids = [p.user_id for p in rows]
    people = {u.id: u for u in (await db.execute(select(User).where(User.id.in_(ids)))).scalars()} if ids else {}

    def person(p: EventParticipant) -> EventPerson | None:
        u = people.get(p.user_id)
        if u is None:
            return None
        return EventPerson(id=u.id, display_name=u.display_name, age=age_of(u.date_of_birth), city=u.city,
                           photo=photo_url(u.profile_photo_key), is_host=u.id == event.creator_id,
                           is_me=u.id == user.id, status=_status(p))

    attendees = [x for x in (person(p) for p in rows if _status(p) == APPROVED) if x]
    attendees.sort(key=lambda a: (not a.is_host, not a.is_me))
    requests = [x for x in (person(p) for p in rows if _status(p) == PENDING) if x] if host else []
    return EventDetailOut(**_to_out(event, user.id).model_dump(), attendees=attendees, requests=requests)


async def join_event(db: AsyncSession, user: User, event_id: str) -> EventOut:
    """Ask to join. The host accepts or declines; the exact location and the
    chat with the host open up right away."""
    from src.modules.notifications import service as notify

    event = await _load(db, event_id)
    if event.event_at < datetime.now(timezone.utc):
        raise ValidationFailedError("This event has already happened.")
    mine = _mine(event, user.id)
    if mine is not None and _status(mine) == DECLINED:
        raise AppError(403, "REQUEST_DECLINED", "The host couldn't accept your request for this event.")
    if mine is None:
        db.add(EventParticipant(event_id=event.id, user_id=user.id, status=PENDING))
        link, ref = f"/events?open={event.id}", f"event-req:{event.id}:{user.id}"
        await notify.create(
            db, event.creator_id, NotificationKind.SYSTEM,
            f"{user.display_name or 'Someone'} wants to join {event.title}",
            "Open the event to accept or decline, or message them first.",
            actor_user_id=user.id, link=link, ref=ref,
        )
        await db.commit()
        event = await _load(db, event.id)
    return _to_out(event, user.id)


async def leave_event(db: AsyncSession, user: User, event_id: str) -> EventOut:
    event = await _load(db, event_id)
    if event.creator_id == user.id:
        raise ValidationFailedError("You're the host. You can't leave your own event.")
    p = _mine(event, user.id)
    if p is not None and _status(p) != DECLINED:
        await db.delete(p)
        await db.commit()
        event = await _load(db, event.id)
    return _to_out(event, user.id)


async def decide_request(db: AsyncSession, host: User, event_id: str, member_id: str, accept: bool) -> EventDetailOut:
    from src.modules.notifications import service as notify

    event = await _load(db, event_id)
    if event.creator_id != host.id:
        raise AppError(403, "FORBIDDEN", "Only the host can accept or decline requests.")
    p = _mine(event, member_id)
    if p is None or _status(p) not in (PENDING, APPROVED, DECLINED):
        raise NotFoundError("This request isn't there any more.")
    p.status = APPROVED if accept else DECLINED
    await notify.create(
        db, member_id, NotificationKind.SYSTEM,
        f"You're in! {event.title}" if accept else f"Update on {event.title}",
        "The host accepted your request. See you there!" if accept else "The host couldn't accept your request this time.",
        actor_user_id=host.id, link=f"/events?open={event.id}", ref=f"event-decision:{event.id}:{member_id}",
    )
    await db.commit()
    return await get_event(db, host, event_id)


async def map_png(db: AsyncSession, user: User, event_id: str) -> bytes:
    from src.modules.events import places

    event = await _load(db, event_id)
    if not can_see_place(event, user.id) or event.latitude is None:
        raise AppError(403, "FORBIDDEN", "Ask to join the event to see the exact location.")
    return await places.static_map(event.latitude, event.longitude)


# ---------------------------------------------------------------- chat with the host
def _chat_limit(user: User) -> int | None:
    """Messages a member can send per event chat: unlimited on the 299 plan and above."""
    from src.modules.subscriptions.service import current_plan

    plan = current_plan(user)
    return None if plan and plan.get("rank", 0) >= 2 else settings.event_chat_free_limit


async def _thread_access(db: AsyncSession, user: User, event_id: str, member_id: str | None) -> tuple[Event, str]:
    event = await _load(db, event_id)
    if event.creator_id == user.id:
        if not member_id or member_id == user.id:
            raise ValidationFailedError("Choose who to message.")
        p = _mine(event, member_id)
        if p is None or _status(p) not in (PENDING, APPROVED):
            raise NotFoundError("This person hasn't asked to join your event.")
        return event, member_id
    if my_status(event, user.id) not in (PENDING, APPROVED):
        raise AppError(403, "FORBIDDEN", "Ask to join the event to message the host.")
    return event, user.id


async def get_thread(db: AsyncSession, user: User, event_id: str, member_id: str | None) -> EventThreadOut:
    event, member = await _thread_access(db, user, event_id, member_id)
    rows = (await db.execute(
        select(EventMessage).where(EventMessage.event_id == event.id, EventMessage.member_id == member)
        .order_by(EventMessage.created_at.asc()).limit(500)
    )).scalars().all()
    other_id = member if event.creator_id == user.id else event.creator_id
    other = (await db.execute(select(User).where(User.id == other_id))).scalar_one_or_none()
    limit = _chat_limit(user)
    used = sum(1 for r in rows if r.sender_id == user.id)
    aad = f"{event.id}:{member}".encode()
    return EventThreadOut(
        event_id=event.id, member_id=member,
        other_name=other.display_name if other else None,
        other_photo=photo_url(other.profile_photo_key) if other else None,
        messages=[EventMessageOut(id=r.id, sender_id=r.sender_id, mine=r.sender_id == user.id,
                                  body=decrypt_text(r.body_encrypted, aad=aad), created_at=r.created_at) for r in rows],
        used=used, limit=limit, locked=limit is not None and used >= limit,
    )


async def send_message(db: AsyncSession, user: User, event_id: str, member_id: str | None, body: str) -> EventThreadOut:
    from src.modules.notifications import service as notify

    event, member = await _thread_access(db, user, event_id, member_id)
    limit = _chat_limit(user)
    if limit is not None:
        used = (await db.execute(select(func.count(EventMessage.id)).where(
            EventMessage.event_id == event.id, EventMessage.member_id == member, EventMessage.sender_id == user.id))).scalar_one()
        if used >= limit:
            raise SubscriptionRequiredError(
                f"You've used all {limit} messages in this event chat. Get the \u20b9299 plan or above for unlimited event chats.")
    text = body.strip()
    if not text:
        raise ValidationFailedError("Write a message first.")
    db.add(EventMessage(event_id=event.id, member_id=member, sender_id=user.id,
                        body_encrypted=encrypt_text(text[:1000], aad=f"{event.id}:{member}".encode())))
    to = member if event.creator_id == user.id else event.creator_id
    await notify.create(
        db, to, NotificationKind.SYSTEM, f"New message about {event.title}",
        f"{user.display_name or 'Someone'}: {text[:80]}", actor_user_id=user.id,
        link=f"/events?open={event.id}&chat={member}", ref=f"event-msg:{event.id}:{member}:{to}",
    )
    await db.commit()
    return await get_thread(db, user, event_id, member_id)
