from fastapi import APIRouter, Depends
from src.database.orm import AsyncSession

from src.core.deps import get_current_user
from src.database.models import User
from src.database.session import get_db
from src.modules.matching import service
from src.modules.matching.schemas import (
    MatchingOptionsOut,
    MatchingProfileIn,
    MatchingProfileOut,
    WizardStateOut,
    WizardStepSaveIn,
    WizardStepSaveOut,
)

router = APIRouter(prefix="/api/matching", tags=["matching"])


@router.get("/options", response_model=MatchingOptionsOut)
async def get_options():
    """The fixed answer catalogues the frontend renders — kept here so
    the choices shown always match what the backend actually accepts."""
    return service.get_options()


@router.get("/me", response_model=MatchingProfileOut)
async def get_my_matching_profile(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await service.get_matching_profile(db, user)


@router.put("/me", response_model=MatchingProfileOut)
async def update_my_matching_profile(
    payload: MatchingProfileIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await service.update_matching_profile(db, user, payload)


# --------------------------------------------------------------------------
# Step-by-step onboarding wizard
# --------------------------------------------------------------------------
@router.get("/wizard-state", response_model=WizardStateOut)
async def get_wizard_state(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await service.get_wizard_state(db, user)


@router.put("/step", response_model=WizardStepSaveOut)
async def save_wizard_step(
    payload: WizardStepSaveIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await service.save_wizard_step(db, user, payload)
