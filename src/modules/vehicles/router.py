from fastapi import APIRouter, Depends, File, UploadFile
from src.database.orm import AsyncSession

from src.core.deps import get_current_user
from src.database.models import User
from src.database.session import get_db
from src.modules.vehicles import service
from src.modules.vehicles.schemas import VehicleConfirmIn, VehicleOut

router = APIRouter(prefix="/api/vehicles", tags=["vehicles"])


@router.post("/scan")
async def scan_plate(image: UploadFile = File(...), user: User = Depends(get_current_user)):
    image_bytes = await image.read()
    return await service.scan_number_plate(image_bytes)


@router.post("/confirm", response_model=VehicleOut)
async def confirm_vehicle(
    payload: VehicleConfirmIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    vehicle = await service.confirm_vehicle(db, user, payload)
    return service.to_vehicle_out(vehicle)
