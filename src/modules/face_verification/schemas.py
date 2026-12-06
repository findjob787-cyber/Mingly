from pydantic import BaseModel

from src.database.models import VerificationStatus


class FaceVerificationOut(BaseModel):
    status: VerificationStatus
    liveness_status: VerificationStatus
    selfie_match_status: VerificationStatus
    failure_reason_code: str | None = None


class ConsentIn(BaseModel):
    consent_given: bool
