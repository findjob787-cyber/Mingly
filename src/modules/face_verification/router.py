from fastapi import APIRouter, Depends, File, Form, UploadFile
from src.database.orm import AsyncSession

from src.core.deps import get_current_user
from src.database.models import User
from src.database.session import get_db
from src.modules.face_verification import service
from src.modules.face_verification.schemas import FaceVerificationOut

router = APIRouter(prefix="/api/face-verification", tags=["face_verification"])


@router.get("/status", response_model=FaceVerificationOut)
async def get_status(user: User = Depends(get_current_user)):
    fv = user.face_verification
    if fv is None:
        from src.database.models import VerificationStatus
        return FaceVerificationOut(
            status=VerificationStatus.NOT_STARTED,
            liveness_status=VerificationStatus.NOT_STARTED,
            selfie_match_status=VerificationStatus.NOT_STARTED,
        )
    return FaceVerificationOut(
        status=fv.verification_status,
        liveness_status=fv.liveness_status,
        selfie_match_status=fv.selfie_match_status,
        failure_reason_code=fv.failure_reason_code,
    )


@router.post("/check")
async def check_frame(frame: UploadFile = File(...), user: User = Depends(get_current_user)):
    """Live checklist for the selfie screen: a small camera frame in, the 5
    checks out (one face, real human, framed, light, sharp). Nothing is stored."""
    import asyncio

    from src.modules.face_verification.quality import analyze

    data = await frame.read()
    if len(data) > 2 * 1024 * 1024:
        from src.core.exceptions import ValidationFailedError
        raise ValidationFailedError("Frame too large.")
    return await asyncio.to_thread(analyze, data)


@router.post("/submit", response_model=FaceVerificationOut)
async def submit(
    consent_given: bool = Form(...),
    selfie: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    selfie_bytes = await selfie.read()
    if not selfie_bytes or len(selfie_bytes) > 8 * 1024 * 1024:
        from src.core.exceptions import ValidationFailedError
        raise ValidationFailedError("Please capture a clear selfie and try again.")
    fv = await service.submit_verification(db, user, consent_given, selfie_bytes)
    if user.profile_complete and user.join_announced_at is None:
        # New member is now visible: tell existing users who match them.
        from src.modules.notifications.service import announce_new_user, fire_and_forget
        fire_and_forget(announce_new_user(user.id))
    return FaceVerificationOut(
        status=fv.verification_status,
        liveness_status=fv.liveness_status,
        selfie_match_status=fv.selfie_match_status,
        failure_reason_code=fv.failure_reason_code,
    )
