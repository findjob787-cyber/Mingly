"""AI Wingman endpoints. Reply suggestions are a Mingly Plus feature;
icebreakers and the bio helper are free (with daily limits)."""
from fastapi import APIRouter, Depends
from src.database.orm import AsyncSession

from src.core.deps import get_current_user
from src.database.models import User
from src.database.session import get_db
from src.modules.ai import service
from src.modules.chat import service as chat
from src.modules.discovery.service import to_card
from src.modules.subscriptions.service import is_plus, require_plus

router = APIRouter(prefix="/api/ai", tags=["ai"])


@router.get("/status")
async def status(user: User = Depends(get_current_user)):
    return {"available": service.configured(), "replies": service.configured() and is_plus(user)}


async def _cards(db: AsyncSession, user: User, match_id: str):
    match = await chat.get_match_for_member(db, match_id, user.id)
    partner = await chat.get_partner(db, match, user.id)
    return to_card(user, user, with_score=False), to_card(user, partner, with_score=False)


@router.post("/replies/{match_id}")
async def replies(match_id: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    require_plus(user, "Wingman reply suggestions are a Mingly Plus feature.")
    me_card, partner_card = await _cards(db, user, match_id)
    history = await chat.get_history(db, match_id, user.id, limit=12)
    msgs = [m.model_dump() for m in history if m.kind == "TEXT"]
    return {"suggestions": await service.reply_suggestions(user.id, me_card, partner_card, msgs)}


@router.post("/icebreakers/{match_id}")
async def icebreakers(match_id: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    me_card, partner_card = await _cards(db, user, match_id)
    return {"icebreakers": await service.icebreakers(user.id, me_card, partner_card)}


@router.post("/bio-options")
async def bio_options(user: User = Depends(get_current_user)):
    me_card = to_card(user, user, with_score=False)
    return {"options": await service.bio_options(user.id, me_card, user.bio)}


@router.post("/bio")
async def bio(user: User = Depends(get_current_user)):
    me_card = to_card(user, user, with_score=False)
    return {"bio": await service.bio_draft(user.id, me_card, user.bio)}
