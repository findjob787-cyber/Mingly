from fastapi import APIRouter, Depends
from src.database.orm import AsyncSession

from src.core.deps import get_current_user
from src.core.responses import ok
from src.database.models import User
from src.database.session import get_db
from src.modules.notifications import service

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


@router.get("")
async def list_notifications(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return {"items": await service.list_for(db, user), "unread": await service.unread_count(db, user)}


@router.get("/unread-count")
async def unread(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return {"unread": await service.unread_count(db, user)}


@router.post("/read-all")
async def read_all(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    await service.mark_all_read(db, user)
    return ok("All caught up.")
