from fastapi import APIRouter, Depends, Response

from src.core.deps import get_current_user
from src.database.models import User
from src.database.orm import AsyncSession
from src.database.session import get_db
from src.modules.live import service

router = APIRouter(prefix="/api/live", tags=["live"])


@router.get("/counts")
async def counts(response: Response, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Badge numbers for the app chrome; the browser polls this every 2 seconds."""
    response.headers["Cache-Control"] = "no-store"
    return await service.counts(db, user)
