from fastapi import APIRouter, Depends, Header, Request
from src.database.orm import AsyncSession

from src.core.deps import get_current_user
from src.database.models import User
from src.database.session import get_db
from src.modules.subscriptions import payments, service
from src.modules.subscriptions.schemas import FailedIn, OrderIn, SimulateIn, SubscriptionStatusOut, VerifyIn

router = APIRouter(prefix="/api/subscription", tags=["subscription"])


@router.get("/me", response_model=SubscriptionStatusOut)
async def my_subscription(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.get_status(db, user)


@router.get("/plans")
async def plans(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return {**payments.plans_payload(), "subscription": (await service.get_status(db, user)).model_dump(),
            "saved_card": await payments.saved_card(db, user)}


@router.post("/order")
async def create_order(payload: OrderIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await payments.create_order(db, user, payload.plan)


@router.post("/verify")
async def verify(payload: VerifyIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await payments.verify(db, user, payload.razorpay_order_id, payload.razorpay_payment_id, payload.razorpay_signature)


@router.post("/failed")
async def failed(payload: FailedIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await payments.mark_failed(db, user, payload.order_id, payload.reason)


@router.post("/simulate")
async def simulate(payload: SimulateIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await payments.simulate(db, user, payload.order_id, payload.outcome)


@router.get("/order/{order_id}")
async def order_status(order_id: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await payments.order_status(db, user, order_id)


@router.get("/payments")
async def payment_history(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return {"items": await payments.history(db, user)}


@router.post("/webhook", include_in_schema=False)
async def webhook(request: Request, x_razorpay_signature: str | None = Header(default=None), db: AsyncSession = Depends(get_db)):
    await payments.handle_webhook(db, await request.body(), x_razorpay_signature)
    return {"received": True}
