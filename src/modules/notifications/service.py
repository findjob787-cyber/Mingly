"""
Notifications: in-app (bell), plus email + SMS copies per user preferences.

announce_new_user(user_id)
    Runs in the background once a new person's profile becomes complete.
    Finds EXISTING users the newcomer is a strong match for (both-way hard
    filters + compatibility >= NOTIFY_MIN_COMPATIBILITY), takes the top
    NOTIFY_MAX_RECIPIENTS, and sends each one an in-app notification, a
    branded HTML email and an SMS. Each recipient gets at most
    NOTIFY_MAX_PER_USER_PER_DAY of these per day (kv_store counter), so nobody
    gets spammed when many people join at once.
"""
import asyncio
import logging
from datetime import datetime, timezone

from src.database.orm import func, select, update
from src.database.orm import AsyncSession

from src.config import get_settings
from src.database.models import Block, Notification, NotificationKind, User
from src.database.session import AsyncSessionLocal
from src.database.kv import kv
from src.modules.media.service import photo_url
from src.modules.discovery.scoring import age_of, compatibility, eligible
from src.modules.notifications.channels import render_email, send_email, send_sms

settings = get_settings()
log = logging.getLogger("mingly.notifications")

_background_tasks: set[asyncio.Task] = set()


def fire_and_forget(coro) -> None:
    """Run a coroutine in the background without blocking the request.
    Holds a reference so the task isn't garbage-collected mid-flight."""
    task = asyncio.create_task(coro)
    _background_tasks.add(task)

    def _done(t: asyncio.Task):
        _background_tasks.discard(t)
        if not t.cancelled() and t.exception():
            log.error("Background task failed: %s", type(t.exception()).__name__)

    task.add_done_callback(_done)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _abs_url(path: str | None) -> str | None:
    if not path:
        return None
    return settings.public_base_url.rstrip("/") + path


# --------------------------------------------------------------------------
# In-app notifications
# --------------------------------------------------------------------------
async def create(
    db: AsyncSession,
    user_id: str,
    kind: NotificationKind,
    title: str,
    body: str | None = None,
    actor_user_id: str | None = None,
    link: str | None = None,
    ref: str | None = None,
) -> Notification:
    n = Notification(user_id=user_id, kind=kind, title=title, body=body, actor_user_id=actor_user_id, link=link,
                     ref=ref)
    db.add(n)
    return n


async def _live_status(db: AsyncSession, user: User, rows) -> dict[str, dict]:
    """Current status for connection / event notifications, so an old
    "X wants to connect" shows Accepted, Declined or Blocked once that happens."""
    from src.database.models import Connection, Event, EventParticipant

    refs = {n.ref for n, _ in rows if n.ref}
    if not refs:
        return {}
    others = {r.split(":", 1)[1] for r in refs if r.startswith(("conn-in:", "conn-out:"))}
    event_ids = {r.split(":", 1)[1] for r in refs if r.startswith("event:")}
    out: dict[str, dict] = {}
    if others:
        conns = (await db.execute(select(Connection).where(
            ((Connection.requester_id == user.id) & Connection.addressee_id.in_(others))
            | ((Connection.addressee_id == user.id) & Connection.requester_id.in_(others))
        ))).scalars().all()
        blocked = set((await db.execute(
            select(Block.blocked_id).where(Block.blocker_id == user.id, Block.blocked_id.in_(others)).union(
                select(Block.blocker_id).where(Block.blocked_id == user.id, Block.blocker_id.in_(others)))
        )).scalars())
        for other in others:
            mine = next((c for c in conns if c.requester_id == user.id and c.addressee_id == other), None)
            theirs = next((c for c in conns if c.requester_id == other and c.addressee_id == user.id), None)
            accepted = next((c for c in (mine, theirs) if c is not None and c.status == "ACCEPTED"), None)
            for direction, row in (("conn-in", theirs), ("conn-out", mine)):
                if other in blocked:
                    st, when = "BLOCKED", None
                elif accepted is not None:
                    st, when = "ACCEPTED", accepted.responded_at
                elif row is None:
                    st, when = "CANCELLED", None
                elif row.status == "DECLINED":
                    # The sender is never told about a decline (no awkwardness).
                    st, when = ("DECLINED", row.responded_at) if direction == "conn-in" else ("PENDING", None)
                else:
                    st, when = "PENDING", None
                out[f"{direction}:{other}"] = {"status": st, "at": when}
    if event_ids:
        events = {e.id: e for e in (await db.execute(select(Event).where(Event.id.in_(event_ids)))).scalars()}
        going = set((await db.execute(select(EventParticipant.event_id).where(
            EventParticipant.user_id == user.id, EventParticipant.event_id.in_(event_ids)))).scalars())
        now = _now()
        for eid in event_ids:
            e = events.get(eid)
            if e is None:
                out[f"event:{eid}"] = {"status": "CANCELLED", "at": None}
                continue
            at = e.event_at if e.event_at.tzinfo else e.event_at.replace(tzinfo=timezone.utc)
            st = "ENDED" if at < now else ("GOING" if eid in going else "NOT_GOING")
            out[f"event:{eid}"] = {"status": st, "at": e.event_at, "title": e.title}
    return out


async def list_for(db: AsyncSession, user: User, limit: int = 60) -> list[dict]:
    result = await db.execute(
        select(Notification, User)
        .outerjoin(User, User.id == Notification.actor_user_id)
        .where(Notification.user_id == user.id)
        .order_by(Notification.created_at.desc())
        .limit(limit)
    )
    rows = result.all()
    live = await _live_status(db, user, rows)
    return [
        {
            "id": n.id,
            "kind": n.kind.value,
            "title": n.title,
            "body": n.body,
            "link": n.link,
            "ref": n.ref,
            "live": live.get(n.ref) if n.ref else None,
            "read": n.read_at is not None,
            "created_at": n.created_at,
            "actor": {"id": actor.id, "display_name": actor.display_name, "profile_photo_key": photo_url(actor.profile_photo_key)}
            if actor
            else None,
        }
        for n, actor in rows
    ]


async def unread_count(db: AsyncSession, user: User) -> int:
    result = await db.execute(
        select(func.count()).select_from(Notification).where(
            Notification.user_id == user.id, Notification.read_at.is_(None)
        )
    )
    return int(result.scalar_one())


async def mark_all_read(db: AsyncSession, user: User) -> None:
    await db.execute(
        update(Notification)
        .where(Notification.user_id == user.id, Notification.read_at.is_(None))
        .values(read_at=_now())
    )
    await db.commit()


# --------------------------------------------------------------------------
# Like / match notifications
# --------------------------------------------------------------------------
def add_like_notification(db: AsyncSession, liker: User, target: User, super_like: bool) -> None:
    """Adds (does not commit) the in-app notification for a like, so it is
    saved in the same transaction as the like itself and can never be lost.
    Tapping it opens the liker's profile (contact details stay hidden until
    the like is accepted and it becomes a match)."""
    name = liker.display_name or "Someone"
    if super_like:
        title, body, kind = f"{name} super liked you!", "They really want to meet you. Tap to view and accept or decline.", NotificationKind.SUPER_LIKE
    else:
        title, body, kind = f"{name} liked you", "Tap to view their profile and accept or decline.", NotificationKind.LIKE
    db.add(Notification(user_id=target.id, kind=kind, title=title, body=body,
                        actor_user_id=liker.id, link=f"/u/{liker.id}"))


async def notify_like(db: AsyncSession, liker: User, target: User, super_like: bool) -> None:
    add_like_notification(db, liker, target, super_like)
    await db.commit()


async def email_like(liker_id: str, target_id: str, super_like: bool) -> None:
    """Background: branded "X liked you" email (respects the user's email setting)."""
    async with AsyncSessionLocal() as db:
        users = {u.id: u for u in (await db.execute(select(User).where(User.id.in_([liker_id, target_id])))).scalars()}
        liker, target = users.get(liker_id), users.get(target_id)
        if liker is None or target is None or not target.notify_email:
            return
        name = liker.display_name or "Someone"
        pct, _ = compatibility(target, liker)
        verified = bool(liker.face_verification and liker.face_verification.verification_status.value == "VERIFIED")
        html = render_email(
            "like.html", recipient_name=target.display_name or "there", person_name=name,
            person_age=age_of(liker.date_of_birth), person_city=liker.city, person_id=liker.id,
            photo_url=_abs_url(photo_url(liker.profile_photo_key)), compatibility=pct, verified=verified, super_like=super_like,
        )
        subject = f"{name} super liked you on {settings.app_name}!" if super_like else f"{name} likes you on {settings.app_name}"
        to = target.email
        text = (f"{name} {'super liked' if super_like else 'liked'} your profile. "
                f"View and accept: {settings.public_base_url}/u/{liker.id}")
    # DB connection is released before the (slow) email send.
    await send_email(to, subject, text, html)


async def notify_match(match_id: str, a_id: str, b_id: str) -> None:
    """Background: in-app + email to both people."""
    async with AsyncSessionLocal() as db:
        users = {u.id: u for u in (await db.execute(select(User).where(User.id.in_([a_id, b_id])))).scalars()}
        if len(users) != 2:
            return
        for me_id, other_id in ((a_id, b_id), (b_id, a_id)):
            me, other = users[me_id], users[other_id]
            await create(
                db, me.id, NotificationKind.MATCH, f"It's a match with {other.display_name or 'someone'}!",
                "Say hi while the spark is fresh.", actor_user_id=other.id, link=f"/chat/{match_id}",
            )
        await db.commit()
        outbox = []
        for me_id, other_id in ((a_id, b_id), (b_id, a_id)):
            me, other = users[me_id], users[other_id]
            if me.notify_email:
                html = render_email(
                    "match.html", recipient_name=me.display_name or "there",
                    person_name=other.display_name or "Someone", match_id=match_id,
                )
                outbox.append((
                    me.email, f"It's a match! {other.display_name or 'Someone'} liked you back",
                    f"You and {other.display_name} matched on {settings.app_name}. "
                    f"Say hi: {settings.public_base_url}/chat/{match_id}",
                    html,
                ))
    for to, subject, text, html in outbox:
        await send_email(to, subject, text, html)


# --------------------------------------------------------------------------
# "Someone new who matches you joined" fan-out
# --------------------------------------------------------------------------
async def _under_daily_cap(user_id: str) -> bool:
    key = f"notify:newperson:{user_id}:{_now():%Y%m%d}"
    try:
        count = await kv.incr(key)
        if count == 1:
            await kv.expire(key, 60 * 60 * 26)
    except Exception as exc:  # noqa: BLE001 - a counter hiccup must not cancel the announcement
        log.warning("new-person daily cap check failed: %s", type(exc).__name__)
        return True
    return count <= settings.notify_max_per_user_per_day


async def announce_new_user(user_id: str) -> None:
    if not settings.notify_new_user_matches:
        return
    async with AsyncSessionLocal() as db:
        newcomer = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if newcomer is None or not newcomer.profile_complete or newcomer.join_announced_at is not None:
            return
        newcomer.join_announced_at = _now()
        await db.commit()

        blocked = select(Block.blocked_id).where(Block.blocker_id == user_id).union(
            select(Block.blocker_id).where(Block.blocked_id == user_id)
        )
        result = await db.execute(
            select(User)
            .where(
                User.id != user_id,
                User.profile_complete.is_(True),
                User.is_paused.is_(False),
                User.id.not_in(blocked),
            )
            .order_by(User.last_active_at.desc().nulls_last(), User.created_at.desc())
            .limit(2000)
        )
        scored: list[tuple[int, list[str], User]] = []
        for i, existing in enumerate(result.scalars()):
            if i % 100 == 0:
                await asyncio.sleep(0)  # yield so live requests aren't delayed by scoring
            if not eligible(existing, newcomer, check_distance=not settings.discovery_expand_distance):
                continue
            pct, reasons = compatibility(existing, newcomer)
            if pct >= settings.notify_min_compatibility:
                scored.append((pct, reasons, existing))
        scored.sort(key=lambda t: t[0], reverse=True)
        recipients = scored[: settings.notify_max_recipients]

        name = newcomer.display_name or "Someone"
        age = age_of(newcomer.date_of_birth)
        verified = bool(
            newcomer.face_verification and newcomer.face_verification.verification_status.value == "VERIFIED"
        )
        link = f"/home?focus={newcomer.id}"
        outbox: list[tuple[User, int, list[str]]] = []
        for pct, reasons, rcpt in recipients:
            if not await _under_daily_cap(rcpt.id):
                continue
            await create(
                db, rcpt.id, NotificationKind.NEW_PERSON,
                f"{name} just joined — {pct}% match",
                reasons[0] if reasons else "Someone new who fits what you're looking for.",
                actor_user_id=newcomer.id, link=link,
            )
            outbox.append((rcpt, pct, reasons))
        await db.commit()  # all in-app notifications in one transaction
        mail = [
            (rcpt.email, rcpt.display_name, pct, reasons) for rcpt, pct, reasons in outbox if rcpt.notify_email
        ]
        texts = [(rcpt.phone, pct) for rcpt, pct, _ in outbox if rcpt.notify_sms]
        newcomer_photo = _abs_url(photo_url(newcomer.profile_photo_key))
        city, newcomer_id = newcomer.city, newcomer.id

    # DB connection released - now the slow part (email / SMS).
    for to, rname, pct, reasons in mail:
        html = render_email(
            "new_person.html",
            recipient_name=rname or "there",
            person_name=name, person_age=age, person_city=city,
            person_id=newcomer_id, photo_url=newcomer_photo,
            compatibility=pct, reasons=reasons, verified=verified,
        )
        await send_email(
            to, f"{name} just joined {settings.app_name} — you're a {pct}% match",
            f"{name} just joined {settings.app_name} and you're a {pct}% match. "
            f"See the profile: {settings.public_base_url}{link}",
            html,
        )
    for phone, pct in texts:
        await send_sms(
            phone,
            f"{settings.app_name}: {name} just joined and you're a {pct}% match! "
            f"Say hi first: {settings.public_base_url}{link}",
        )
    sent = len(outbox)
    log.info("New-user announce: %d recipients notified", sent)


def users_blocking_query(user_id: str):
    """Ids hidden from user_id because of a block in either direction."""
    return select(Block.blocked_id).where(Block.blocker_id == user_id).union(
        select(Block.blocker_id).where(Block.blocked_id == user_id)
    )


