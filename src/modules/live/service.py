"""
Live counters for the badges, polled by the browser every 2 seconds:

  notifications  unread items in the bell (connection requests, likes, matches...)
  requests       connection requests waiting for YOUR answer (People)
  messages       unread chat messages, all conversations together
  chats          how many conversations have unread messages

Cheap on purpose: a handful of indexed counts, and the answer is kept for
about a second per user, so several open tabs cost one lookup, not many.
"""
from __future__ import annotations

import asyncio
import time

from src.database.models import ChatMessage, Connection, Match, User
from src.database.orm import AsyncSession, func, or_, select
from src.modules.discovery.service import hidden_ids
from src.modules.notifications import service as notifications

_TTL = 1.0
_cache: dict[str, tuple[float, dict]] = {}


async def counts(db: AsyncSession, user: User) -> dict:
    hit = _cache.get(user.id)
    now = time.monotonic()
    if hit and now - hit[0] < _TTL:
        return hit[1]

    hidden_q = hidden_ids(user.id)
    unread_notifications, hidden, requests, matches = await asyncio.gather(
        notifications.unread_count(db, user),
        _scalars(db, hidden_q),
        _pending_requests(db, user.id, hidden_q),
        _scalars(db, select(Match.id, Match.user_a_id, Match.user_b_id).where(
            or_(Match.user_a_id == user.id, Match.user_b_id == user.id)), rows=True),
    )
    # Conversations with someone you blocked (or who blocked you) are hidden everywhere.
    match_ids = [mid for mid, a, b in matches if (b if a == user.id else a) not in hidden]
    per_chat: dict[str, int] = {}
    if match_ids:
        rows = (await db.execute(
            select(ChatMessage.match_id, func.count())
            .where(ChatMessage.match_id.in_(match_ids), ChatMessage.sender_id != user.id, ChatMessage.read_at.is_(None))
            .group_by(ChatMessage.match_id)
        )).all()
        per_chat = {mid: int(n) for mid, n in rows}

    data = {
        "notifications": int(unread_notifications),
        "requests": int(requests),
        "messages": sum(per_chat.values()),
        "chats": len(per_chat),
    }
    if len(_cache) > 5000:
        _cache.clear()
    _cache[user.id] = (now, data)
    return data


async def _scalars(db: AsyncSession, stmt, rows: bool = False):
    res = await db.execute(stmt)
    return res.all() if rows else set(res.scalars())


async def _pending_requests(db: AsyncSession, user_id: str, hidden_q) -> int:
    return (await db.execute(
        select(func.count()).select_from(Connection).where(
            Connection.addressee_id == user_id,
            Connection.status == "PENDING",
            Connection.requester_id.not_in(hidden_q),
        )
    )).scalar() or 0
