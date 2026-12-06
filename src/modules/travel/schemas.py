from datetime import datetime

from pydantic import BaseModel

from src.database.models import TransportMode, TravelPlanStatus, VerificationStatus


class TravelPlanCreateIn(BaseModel):
    origin: str
    destination: str
    transport_mode: TransportMode
    vehicle_id: str | None = None
    departure_at: datetime | None = None
    return_at: datetime | None = None
    travel_budget: int | None = None
    currency: str = "INR"
    available_seats: int | None = None
    purpose: str | None = None
    description: str | None = None


class TravelPlanOut(BaseModel):
    id: str
    origin: str
    destination: str
    transport_mode: TransportMode
    departure_at: datetime | None
    available_seats: int | None
    purpose: str | None
    status: TravelPlanStatus

    class Config:
        from_attributes = True


class TravelPlanPublicOut(BaseModel):
    """What OTHER users see — exact seat/PNR/registration stay private per spec."""
    id: str
    traveller_display_name: str | None
    traveller_verified: bool
    origin: str
    destination: str
    transport_mode: TransportMode
    available_seats: int | None


class TicketExtractionOut(BaseModel):
    transport_type: str
    from_station: str | None
    to_station: str | None
    journey_date: str | None
    ocr_confidence: int
    verification_status: VerificationStatus
