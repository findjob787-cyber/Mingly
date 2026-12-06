from fastapi import APIRouter, Depends
from src.database.orm import AsyncSession

from src.core.deps import get_current_user
from src.database.models import User, VerificationStatus
from src.database.session import get_db
from src.modules.travel import service
from src.modules.travel.schemas import TravelPlanCreateIn, TravelPlanOut, TravelPlanPublicOut

router = APIRouter(prefix="/api/travel", tags=["travel"])


@router.post("/plans", response_model=TravelPlanOut)
async def create_plan(
    payload: TravelPlanCreateIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    plan = await service.create_travel_plan(db, user, payload)
    return plan


@router.post("/plans/{plan_id}/publish", response_model=TravelPlanOut)
async def publish_plan(
    plan_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    plan = await service.publish_plan(db, user, plan_id)
    return plan


@router.get("/discover", response_model=list[TravelPlanPublicOut])
async def discover_plans(db: AsyncSession = Depends(get_db)):
    pairs = await service.list_published_plans(db)
    out: list[TravelPlanPublicOut] = []
    for plan, traveller in pairs:
        verified = (
            traveller.face_verification is not None
            and traveller.face_verification.verification_status == VerificationStatus.VERIFIED
        )
        out.append(
            TravelPlanPublicOut(
                id=plan.id,
                traveller_display_name=traveller.display_name,
                traveller_verified=verified,
                origin=plan.origin,
                destination=plan.destination,
                transport_mode=plan.transport_mode,
                available_seats=plan.available_seats,
            )
        )
    return out
