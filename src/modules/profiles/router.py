from fastapi import APIRouter, Depends, File, Response, UploadFile
from src.database.orm import AsyncSession

from src.core.deps import get_current_user
from src.core.exceptions import ValidationFailedError
from src.database.models import User
from src.database.session import get_db
from src.modules.profiles import service
from src.core.responses import ok
from src.modules.profiles.schemas import (
    LocationUpdateIn,
    ProfileEditIn,
    ProfileOut,
    ProfileUpdateIn,
    PromptsIn,
    SettingsIn,
)

router = APIRouter(prefix="/api/profile", tags=["profiles"])


@router.get("/me", response_model=ProfileOut)
async def get_my_profile(user: User = Depends(get_current_user)):
    return service.to_profile_out(user)


@router.put("/me", response_model=ProfileOut)
async def update_my_profile(
    payload: ProfileUpdateIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    updated = await service.update_profile(db, user, payload)
    return service.to_profile_out(updated)


@router.post("/location", response_model=ProfileOut)
async def update_my_location(
    payload: LocationUpdateIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    updated = await service.update_location(db, user, payload)
    return service.to_profile_out(updated)


@router.post("/photos", response_model=ProfileOut)
async def upload_gallery_photos(
    photo_2: UploadFile | None = File(default=None),
    photo_3: UploadFile | None = File(default=None),
    photo_4: UploadFile | None = File(default=None),
    photo_5: UploadFile | None = File(default=None),  # second selfie
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Photos 2-4 (the 3 photos) and 5 (second selfie). Slot 1 is the verification selfie."""
    files = {slot: f for slot, f in ((2, photo_2), (3, photo_3), (4, photo_4), (5, photo_5)) if f is not None}
    if not files:
        raise ValidationFailedError("Attach at least one photo.")

    photo_bytes: dict[int, bytes] = {}
    for slot, f in files.items():
        if f.content_type not in ("image/jpeg", "image/png", "image/webp"):
            raise ValidationFailedError("Only JPEG, PNG or WEBP photos are allowed.")
        data = await f.read()
        if len(data) > 8 * 1024 * 1024:
            raise ValidationFailedError("That photo is too large (max 8 MB).")
        photo_bytes[slot] = data

    updated = await service.add_gallery_photos(db, user, photo_bytes)
    return service.to_profile_out(updated)


@router.patch("/me", response_model=ProfileOut)
async def edit_my_profile(payload: ProfileEditIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return service.to_profile_out(await service.edit_profile(db, user, payload))


@router.put("/settings", response_model=ProfileOut)
async def update_settings(payload: SettingsIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return service.to_profile_out(await service.update_settings(db, user, payload))


@router.get("/prompt-questions")
async def prompt_questions():
    return {"questions": service.PROMPT_QUESTIONS}


@router.put("/prompts", response_model=ProfileOut)
async def save_prompts(payload: PromptsIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return service.to_profile_out(await service.save_prompts(db, user, payload))


@router.delete("/me")
async def delete_my_account(response: Response, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    from src.core import sessions

    await service.delete_account(db, user)
    sessions.clear_cookies(response)
    return ok("Your account and all your data have been permanently deleted.")
