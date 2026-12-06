"""Serves profile photos stored in the database (see media/service.py)."""
import re

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from src.database.orm import AsyncSession

from src.database.session import get_db
from src.modules.media import service

router = APIRouter(tags=["media"])
_ID = re.compile(r"^[0-9a-f]{32}$")


@router.get("/media/{media_id}", include_in_schema=False)
async def get_media(media_id: str, db: AsyncSession = Depends(get_db)):
    if not _ID.match(media_id):
        return Response(status_code=404)
    found = await service.load(db, media_id)
    if found is None:
        return Response(status_code=404)
    data, mime = found
    # Each upload gets a new id, so the bytes behind an id never change.
    return Response(
        content=data, media_type=mime,
        headers={"Cache-Control": "public, max-age=31536000, immutable", "X-Content-Type-Options": "nosniff"},
    )
