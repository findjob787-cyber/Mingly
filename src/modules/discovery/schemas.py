from pydantic import BaseModel, Field


class SwipeIn(BaseModel):
    target_user_id: str = Field(min_length=1, max_length=36)
    decision: str  # "LIKE" | "SUPER_LIKE" | "PASS"


class TargetIn(BaseModel):
    user_id: str = Field(min_length=1, max_length=36)


class ReportIn(BaseModel):
    user_id: str = Field(min_length=1, max_length=36)
    reason: str  # FAKE_PROFILE | INAPPROPRIATE | HARASSMENT | SCAM | UNDERAGE | OTHER
    details: str | None = Field(default=None, max_length=1000)
