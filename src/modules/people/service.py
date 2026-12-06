"""
People directory - everyone on Mingly, like browsing profiles on Instagram.

  - No discovery filters (age, gender, distance): every member who isn't
    paused or blocked is listed.
  - Phone number and email are NEVER exposed here until the other person
    accepts a connection request (or you are matched). Before that, only the
    public profile is visible.
  - Connection flow: A sends a request -> B gets a notification -> B accepts
    (contact details shared both ways) or declines (A is not told; the
    request simply stays "Requested" for A, so declining is never awkward).
    If both send a request to each other, they are connected straight away.
"""
from datetime import datetime, timezone

from src.database.orm import and_, delete, or_, select
from src.database.orm import IntegrityError
from src.database.orm import AsyncSession

from src.core.exceptions import NotFoundError, ValidationFailedError
from src.database.models import Connection, Match, NotificationKind, User
from src.modules.discovery.scoring import age_of
from src.modules.discovery.service import _activity_label, _is_verified, hidden_ids, match_pair, to_card
from src.modules.media.service import photo_url
from src.modules.notifications import service as notify

PENDING, ACCEPTED, DECLINED = "PENDING", "ACCEPTED", "DECLINED"
PAGE = 30


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _connections(db: AsyncSession, me: str) -> dict[str, str]:
    """other_user_id -> status as *I* should see it:
    NONE | REQUESTED (I asked) | INCOMING (they asked) | CONNECTED."""
    rows = (await db.execute(
        select(Connection).where(or_(Connection.requester_id == me, Connection.addressee_id == me))
    )).scalars().all()
    out: dict[str, str] = {}
    for c in rows:
        mine = c.requester_id == me
        other = c.addressee_id if mine else c.requester_id
        if c.status == ACCEPTED:
            out[other] = "CONNECTED"
        elif mine:  # a declined request still just looks "Requested" to the sender
            out.setdefault(other, "REQUESTED")
        elif c.status == PENDING:
            out.setdefault(other, "INCOMING")
    return out


async def _status_with(db: AsyncSession, me: str, other: str) -> str:
    return (await _connections(db, me)).get(other, "NONE")


async def _match_id(db: AsyncSession, a: str, b: str) -> str | None:
    x, y = match_pair(a, b)
    return (await db.execute(select(Match.id).where(Match.user_a_id == x, Match.user_b_id == y))).scalar_one_or_none()


async def _matched(db: AsyncSession, a: str, b: str) -> bool:
    return await _match_id(db, a, b) is not None


async def _ensure_chat(db: AsyncSession, a: str, b: str) -> None:
    """Accepted connection -> a private chat room for the two of them (the
    same room type a mutual like creates). Added in the caller's transaction."""
    if await _match_id(db, a, b) is None:
        x, y = match_pair(a, b)
        db.add(Match(user_a_id=x, user_b_id=y))


def contact_details(target: User, connected: bool) -> dict:
    """Phone and email of `target`, or nothing. They are shown only when the
    person switched "Share my contact with connections" on AND the viewer has an
    accepted connection with them. A mutual like / chat room is NOT enough."""
    if connected and target.share_contact is True:
        return {"phone": target.phone, "email": target.email, "contact_private": False}
    return {"phone": None, "email": None, "contact_private": True}


def _tile(u: User, status: str) -> dict:
    return {
        "id": u.id,
        "display_name": u.display_name or "Mingly member",
        "age": age_of(u.date_of_birth),
        "city": u.city,
        "photo": photo_url(u.profile_photo_key),
        "verified": _is_verified(u),
        "activity": _activity_label(u),
        "connection": status,
    }


async def list_people(db: AsyncSession, me: User, q: str | None, offset: int) -> dict:
    users = (await db.execute(
        select(User)
        .where(User.id != me.id, User.is_paused.is_(False), User.id.not_in(hidden_ids(me.id)))
        .order_by(User.last_active_at.desc().nulls_last(), User.created_at.desc())
        .limit(1000)
    )).scalars().all()
    # People shows everyone - no age or distance filters - but respects who
    # you're interested in (Men / Women / Everyone).
    from src.modules.discovery.scoring import _gender_ok

    users = [u for u in users if _gender_ok(me.interested_in, u.gender)]
    if q:
        needle = q.strip().lower()
        users = [u for u in users if needle in (u.display_name or "").lower() or needle in (u.city or "").lower()]
    statuses = await _connections(db, me.id)
    page = users[offset: offset + PAGE]
    rooms = {}
    if page:
        ids = [u.id for u in page]
        for m in (await db.execute(select(Match).where(
                or_(and_(Match.user_a_id == me.id, Match.user_b_id.in_(ids)),
                    and_(Match.user_b_id == me.id, Match.user_a_id.in_(ids)))))).scalars():
            rooms[m.user_b_id if m.user_a_id == me.id else m.user_a_id] = m.id
    incoming = sum(1 for s in statuses.values() if s == "INCOMING")
    return {
        "people": [{**_tile(u, statuses.get(u.id, "NONE")), "match_id": rooms.get(u.id)} for u in page],
        "next_offset": offset + PAGE if offset + PAGE < len(users) else None,
        "total": len(users),
        "incoming_requests": incoming,
    }


async def _target(db: AsyncSession, me: User, user_id: str) -> User:
    if user_id == me.id:
        raise ValidationFailedError("That's your own profile.")
    u = (await db.execute(
        select(User).where(User.id == user_id, User.id.not_in(hidden_ids(me.id)))
    )).scalar_one_or_none()
    if u is None:
        raise NotFoundError("This profile is no longer available.")
    return u


async def get_person(db: AsyncSession, me: User, user_id: str) -> dict:
    from src.modules.subscriptions.service import can_call

    u = await _target(db, me, user_id)
    status = await _status_with(db, me.id, u.id)
    match_id = await _match_id(db, me.id, u.id)
    if status == "CONNECTED" and match_id is None:  # connected before chat rooms existed
        await _ensure_chat(db, me.id, u.id)
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
        match_id = await _match_id(db, me.id, u.id)
    card = to_card(me, u, with_score=False)
    card["photos"] = card.get("photos") or []
    return {
        **card,
        "connection": status,
        "matched": match_id is not None,
        "match_id": match_id,            # chat room, once connected or matched
        "can_call": can_call(me),         # audio / video calls: paid plans only
        # Phone / email: only if they allowed it AND you are connected.
        **contact_details(u, status == "CONNECTED"),
    }


async def _pair(db: AsyncSession, a: str, b: str) -> Connection | None:
    return (await db.execute(
        select(Connection).where(Connection.requester_id == a, Connection.addressee_id == b)
    )).scalar_one_or_none()


async def connect(db: AsyncSession, me: User, user_id: str) -> dict:
    target = await _target(db, me, user_id)
    name = target.display_name or "this member"
    mine = await _pair(db, me.id, target.id)
    theirs = await _pair(db, target.id, me.id)

    if (mine and mine.status == ACCEPTED) or (theirs and theirs.status == ACCEPTED):
        return {"connection": "CONNECTED", "message": f"You're already connected with {name}."}

    if theirs and theirs.status == PENDING:  # they asked first -> accept
        return await respond(db, me, target.id, accept=True)

    if mine:
        return {"connection": "REQUESTED", "message": f"Your request to {name} is still waiting for a reply."}

    db.add(Connection(requester_id=me.id, addressee_id=target.id, status=PENDING))
    await notify.create(
        db, target.id, NotificationKind.SYSTEM,
        f"{me.display_name or 'Someone'} wants to connect with you",
        "Accept to share contact details with each other. Your number and email stay private until you do.",
        actor_user_id=me.id, link=f"/people?open={me.id}", ref=f"conn-in:{me.id}",
    )
    await notify.create(
        db, me.id, NotificationKind.SYSTEM,
        f"Connection request sent to {name}",
        "Contact details are shared only when they accept.",
        actor_user_id=target.id, link=f"/people?open={target.id}", ref=f"conn-out:{target.id}",
    )
    try:
        await db.commit()
    except IntegrityError:  # double tap
        await db.rollback()
    return {
        "connection": "REQUESTED",
        "message": f"Request sent to {name}. Contact details will be shared once they accept.",
    }


async def respond(db: AsyncSession, me: User, requester_id: str, *, accept: bool) -> dict:
    row = await _pair(db, requester_id, me.id)
    if row is None or row.status != PENDING:
        raise NotFoundError("This request is no longer pending.")
    requester = await _target(db, me, requester_id)
    name = requester.display_name or "this member"
    row.status = ACCEPTED if accept else DECLINED
    row.responded_at = _now()
    if accept:
        # If I had also requested them, that row is now redundant.
        await db.execute(delete(Connection).where(
            Connection.requester_id == me.id, Connection.addressee_id == requester_id))
        await _ensure_chat(db, me.id, requester_id)
        await notify.create(
            db, requester_id, NotificationKind.SYSTEM,
            f"{me.display_name or 'Someone'} accepted your request",
            "You're connected. You can chat now, and your contact details are shared with each other.",
            actor_user_id=me.id, link=f"/people?open={me.id}", ref=f"conn-out:{me.id}",
        )
    try:
        await db.commit()
    except IntegrityError:  # the chat room was created at the same moment by the other side
        await db.rollback()
        row = await _pair(db, requester_id, me.id)
        if row is not None and row.status == PENDING:
            row.status = ACCEPTED if accept else DECLINED
            row.responded_at = _now()
            await db.commit()
    if accept:
        return {"connection": "CONNECTED", "match_id": await _match_id(db, me.id, requester_id),
                "message": f"You're now connected with {name}. You can chat now, and contact details are shared."}
    return {"connection": "NONE", "message": f"Request from {name} declined. They won't be notified."}


async def remove(db: AsyncSession, me: User, user_id: str) -> dict:
    await db.execute(delete(Connection).where(or_(
        and_(Connection.requester_id == me.id, Connection.addressee_id == user_id),
        and_(Connection.requester_id == user_id, Connection.addressee_id == me.id),
    )))
    await db.commit()
    return {"connection": "NONE", "message": "Removed. Contact details are no longer shared."}


async def incoming(db: AsyncSession, me: User) -> list[dict]:
    rows = (await db.execute(
        select(Connection, User).join(User, User.id == Connection.requester_id)
        .where(Connection.addressee_id == me.id, Connection.status == PENDING,
               Connection.requester_id.not_in(hidden_ids(me.id)))
        .order_by(Connection.created_at.desc())
    )).all()
    return [{**_tile(u, "INCOMING"), "requested_at": c.created_at} for c, u in rows]
