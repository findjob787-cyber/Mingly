"""People directory + connection requests (see people/service.py)."""
from fastapi import APIRouter, Depends, Query
from src.database.orm import AsyncSession

from src.core.deps import get_current_user
from src.database.models import User
from src.database.session import get_db
from src.modules.people import service

router = APIRouter(prefix="/api/people", tags=["people"])


@router.get("")
async def people(
    q: str | None = Query(default=None, max_length=60),
    offset: int = Query(default=0, ge=0, le=5000),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_people(db, user, q, offset)


@router.get("/requests")
async def requests(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return {"items": await service.incoming(db, user)}


@router.get("/{user_id}")
async def person(user_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await service.get_person(db, user, user_id)


@router.post("/{user_id}/connect")
async def connect(user_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await service.connect(db, user, user_id)


@router.post("/{user_id}/accept")
async def accept(user_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await service.respond(db, user, user_id, accept=True)


@router.post("/{user_id}/decline")
async def decline(user_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await service.respond(db, user, user_id, accept=False)


@router.delete("/{user_id}/connection")
async def remove(user_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await service.remove(db, user, user_id)
