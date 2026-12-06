from datetime import datetime

from pydantic import BaseModel, Field


class SubscriptionStatusOut(BaseModel):
    status: str  # "TRIAL" | "ACTIVE" | "EXPIRED"
    is_active: bool
    trial_ends_at: datetime
    subscription_ends_at: datetime | None
    profiles_viewed_count: int
    free_profile_view_limit: int
    distinct_chat_partners_count: int
    trial_chat_partner_limit: int
    price_inr: int
    subscription_days: int
    plan_code: str | None = None
    plan_name: str = "Free"
    calls: bool = False
    chat_partner_limit: int = 1
    chat_partners_used: int = 0
    plan_ends_at: datetime | None = None   # when the plan running now ends
    upcoming: list[dict] = []              # plans bought in advance, in order


class OrderIn(BaseModel):
    plan: str = Field(min_length=3, max_length=30)


class VerifyIn(BaseModel):
    razorpay_order_id: str = Field(min_length=5, max_length=64)
    razorpay_payment_id: str = Field(min_length=5, max_length=64)
    razorpay_signature: str = Field(min_length=10, max_length=128)


class FailedIn(BaseModel):
    order_id: str = Field(min_length=5, max_length=64)
    reason: str | None = Field(default=None, max_length=255)


class SimulateIn(BaseModel):
    order_id: str = Field(min_length=5, max_length=64)
    outcome: str = "success"  # success | failure
