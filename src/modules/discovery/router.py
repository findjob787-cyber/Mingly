from fastapi import APIRouter, Depends, Query
from src.database.orm import AsyncSession

from src.core.deps import get_current_user
from src.database.models import User
from src.database.session import get_db
from src.modules.discovery import service
from src.modules.discovery.schemas import ReportIn, SwipeIn, TargetIn

router = APIRouter(prefix="/api/discovery", tags=["discovery"])


@router.get("/deck")
async def deck(
    focus: str | None = Query(default=None, max_length=36),
    offset: int = Query(default=0, ge=0, le=5000),
    sort: str = Query(default="best", pattern="^(best|nearby)$"),
    q: str | None = Query(default=None, max_length=60),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    page = await service.get_deck(db, user, offset=offset, focus=focus, sort=sort, q=(q or "").strip() or None)
    return {**page, "super_likes_left": await service.super_likes_left(user)}


@router.post("/swipe")
async def swipe(payload: SwipeIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.swipe(db, user, payload.target_user_id, payload.decision)


@router.post("/rewind")
async def rewind(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.rewind(db, user)


@router.get("/likes")
async def likes(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    data = await service.likes_overview(db, user)
    return {**data, "items": data["received"]}


@router.get("/profile/{target_user_id}")
async def profile(target_user_id: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.get_profile(db, user, target_user_id)


@router.get("/matches")
async def matches(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return {"items": await service.list_my_matches(db, user)}


@router.post("/unmatch/{match_id}")
async def unmatch(match_id: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.unmatch(db, user, match_id)


@router.post("/block")
async def block(payload: TargetIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.block(db, user, payload.user_id)


@router.post("/unblock")
async def unblock(payload: TargetIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.unblock(db, user, payload.user_id)


@router.post("/report")
async def report(payload: ReportIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.report(db, user, payload.user_id, payload.reason, payload.details)


@router.get("/stats")
async def stats(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.stats(db, user)
