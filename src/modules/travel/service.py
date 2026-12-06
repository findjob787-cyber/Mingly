from src.database.orm import select
from src.database.orm import AsyncSession
from src.database.orm import selectinload

from src.database.models import (
    TravelDocument,
    TravelDocumentType,
    TravelPlan,
    TravelPlanStatus,
    User,
    VerificationStatus,
)
from src.modules.travel.schemas import TravelPlanCreateIn


async def create_travel_plan(db: AsyncSession, user: User, payload: TravelPlanCreateIn) -> TravelPlan:
    plan = TravelPlan(
        user_id=user.id,
        origin=payload.origin,
        destination=payload.destination,
        transport_mode=payload.transport_mode,
        vehicle_id=payload.vehicle_id,
        departure_at=payload.departure_at,
        return_at=payload.return_at,
        travel_budget=payload.travel_budget,
        currency=payload.currency,
        available_seats=payload.available_seats,
        purpose=payload.purpose,
        description=payload.description,
        # Starts as DRAFT; a plan only becomes PUBLISHED once the traveller
        # explicitly publishes it (and, where relevant, evidence is attached).
        status=TravelPlanStatus.DRAFT,
    )
    db.add(plan)
    await db.commit()
    await db.refresh(plan)
    return plan


async def publish_plan(db: AsyncSession, user: User, plan_id: str) -> TravelPlan:
    plan = await _get_owned_plan(db, user, plan_id)
    plan.status = TravelPlanStatus.PUBLISHED
    await db.commit()
    await db.refresh(plan)
    return plan


async def _get_owned_plan(db: AsyncSession, user: User, plan_id: str) -> TravelPlan:
    from src.core.exceptions import ForbiddenError, NotFoundError

    result = await db.execute(select(TravelPlan).where(TravelPlan.id == plan_id))
    plan = result.scalar_one_or_none()
    if plan is None:
        raise NotFoundError("Travel plan not found.")
    if plan.user_id != user.id:
        raise ForbiddenError("This travel plan doesn't belong to you.")
    return plan


async def list_published_plans(db: AsyncSession) -> list[tuple[TravelPlan, User]]:
    result = await db.execute(
        select(TravelPlan)
        .where(TravelPlan.status == TravelPlanStatus.PUBLISHED)
        .options(selectinload(TravelPlan.user).selectinload(User.face_verification))
        .order_by(TravelPlan.created_at.desc())
    )
    plans = result.scalars().all()
    return [(plan, plan.user) for plan in plans]


async def attach_ticket(
    db: AsyncSession,
    user: User,
    plan_id: str,
    document_type: TravelDocumentType,
    storage_key: str,
) -> TravelDocument:
    plan = await _get_owned_plan(db, user, plan_id)

    # OCR success != verification. See module docstring in verification
    # pipeline — status stays PENDING until an authorized provider confirms it.
    doc = TravelDocument(
        travel_plan_id=plan.id,
        document_type=document_type,
        storage_key=storage_key,
        verification_status=VerificationStatus.PENDING,
    )
    db.add(doc)

    plan.status = TravelPlanStatus.PENDING_VERIFICATION
    await db.commit()
    await db.refresh(doc)
    return doc
