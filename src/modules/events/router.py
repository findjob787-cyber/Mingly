from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from src.database.orm import AsyncSession

from src.core.deps import get_current_user
from src.database.models import User
from src.database.session import get_db
from src.modules.events import places, service
from src.modules.events.schemas import EventCreateIn, EventDetailOut, EventMessageIn, EventOut, EventThreadOut
from src.modules.events.types import EVENT_TYPES

router = APIRouter(prefix="/api/events", tags=["events"])
maps_router = APIRouter(tags=["events"])  # images can't go through the encrypted /api channel


@router.get("", response_model=list[EventOut])
async def list_events(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.list_upcoming(db, user)


@router.get("/mine", response_model=list[EventOut])
async def my_events(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.list_mine(db, user)


@router.get("/types")
async def event_types(user: User = Depends(get_current_user)):
    return {"types": [{"value": v, "label": l, "emoji": e} for v, l, e in EVENT_TYPES],
            "places": places.configured()}


@router.get("/places")
async def place_search(q: str = Query(default="", max_length=120), user: User = Depends(get_current_user)):
    near = (user.latitude, user.longitude) if user.latitude is not None and user.longitude is not None else None
    return {"results": await places.search(q, near)}


@router.post("", response_model=EventOut)
async def create_event(payload: EventCreateIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.create_event(db, user, payload)


@router.get("/{event_id}", response_model=EventDetailOut)
async def event_detail(event_id: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.get_event(db, user, event_id)


@router.post("/{event_id}/join", response_model=EventOut)
async def join_event(event_id: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.join_event(db, user, event_id)


@router.post("/{event_id}/leave", response_model=EventOut)
async def leave_event(event_id: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.leave_event(db, user, event_id)


@router.post("/{event_id}/requests/{member_id}/{decision}", response_model=EventDetailOut)
async def decide(event_id: str, member_id: str, decision: str, db: AsyncSession = Depends(get_db),
                 user: User = Depends(get_current_user)):
    return await service.decide_request(db, user, event_id, member_id, decision == "accept")


@router.get("/{event_id}/chat", response_model=EventThreadOut)
async def chat(event_id: str, member: str | None = None, db: AsyncSession = Depends(get_db),
               user: User = Depends(get_current_user)):
    return await service.get_thread(db, user, event_id, member)


@router.post("/{event_id}/chat", response_model=EventThreadOut)
async def chat_send(event_id: str, payload: EventMessageIn, member: str | None = None,
                    db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.send_message(db, user, event_id, member, payload.body)


@maps_router.get("/event-map/{event_id}.png", include_in_schema=False)
async def event_map(event_id: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    png = await service.map_png(db, user, event_id)
    kind = "image/jpeg" if png[:3] == b"\xff\xd8\xff" else "image/png"
    return Response(png, media_type=kind, headers={"Cache-Control": "private, max-age=86400"})
