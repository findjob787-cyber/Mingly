from pydantic import BaseModel

from src.database.models import VehicleType, VerificationStatus


class VehicleOut(BaseModel):
    id: str
    vehicle_type: VehicleType
    brand: str | None
    model: str | None
    registration_number_masked: str
    ocr_confidence: int | None
    verification_status: VerificationStatus

    class Config:
        from_attributes = True


class VehicleConfirmIn(BaseModel):
    vehicle_type: VehicleType
    brand: str | None = None
    model: str | None = None
    # The number the OCR extracted, shown back to the user for confirmation
    # before anything is saved — see vehicles/service.py confirm_vehicle().
    registration_number: str
