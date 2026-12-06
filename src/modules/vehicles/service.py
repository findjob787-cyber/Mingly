import hashlib
import hmac

from src.database.orm import AsyncSession

from src.config import get_settings
from src.core.exceptions import ValidationFailedError
from src.database.models import User, Vehicle, VehicleType, VerificationStatus
from src.modules.vehicles.schemas import VehicleConfirmIn
from src.modules.vehicles.verification import extract_plate_text, is_valid_format, normalize_plate

settings = get_settings()


def _encrypt_registration(plate: str) -> str:
    """
    Placeholder "encryption" — base64 only, NOT secure. Replace with real
    field-level encryption (e.g. AES-GCM via a KMS-held key) before storing
    any real registration number. This exists only so the column has a
    predictable shape during development.
    """
    import base64

    return base64.b64encode(plate.encode("utf-8")).decode("ascii")


def _registration_hash(plate: str) -> str:
    """Keyed HMAC so duplicate lookups don't need an ordinary unsalted hash."""
    key = settings.jwt_secret_key.encode("utf-8")
    return hmac.new(key, plate.encode("utf-8"), hashlib.sha256).hexdigest()


def _mask_registration(plate: str) -> str:
    if len(plate) <= 4:
        return "*" * len(plate)
    return "*" * (len(plate) - 4) + plate[-4:]


async def scan_number_plate(image_bytes: bytes) -> dict:
    ocr_result = await extract_plate_text(image_bytes)
    normalized = normalize_plate(ocr_result.normalized or ocr_result.raw_text)
    format_valid = is_valid_format(normalized) if normalized else False
    return {
        "raw_text": ocr_result.raw_text,
        "normalized": normalized,
        "ocr_confidence": ocr_result.confidence,
        "format_valid": format_valid,
        # Explicitly never true from OCR alone — see verification.py docstring.
        "ownership_verified": False,
    }


async def confirm_vehicle(db: AsyncSession, user: User, payload: VehicleConfirmIn) -> Vehicle:
    normalized = normalize_plate(payload.registration_number)
    if not normalized:
        raise ValidationFailedError("Registration number is required.")
    if not is_valid_format(normalized):
        raise ValidationFailedError(
            "That doesn't look like a valid registration number format. Please check and retry."
        )

    vehicle = Vehicle(
        user_id=user.id,
        vehicle_type=VehicleType(payload.vehicle_type),
        brand=payload.brand,
        model=payload.model,
        registration_number_encrypted=_encrypt_registration(normalized),
        registration_number_hash=_registration_hash(normalized),
        verification_status=VerificationStatus.PENDING,
    )
    db.add(vehicle)
    await db.commit()
    await db.refresh(vehicle)
    return vehicle


def to_vehicle_out(vehicle: Vehicle) -> dict:
    import base64

    plate = base64.b64decode(vehicle.registration_number_encrypted).decode("utf-8")
    return {
        "id": vehicle.id,
        "vehicle_type": vehicle.vehicle_type,
        "brand": vehicle.brand,
        "model": vehicle.model,
        "registration_number_masked": _mask_registration(plate),
        "ocr_confidence": vehicle.ocr_confidence,
        "verification_status": vehicle.verification_status,
    }
