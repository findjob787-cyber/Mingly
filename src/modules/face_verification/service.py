from datetime import datetime, timezone

from src.database.orm import AsyncSession

from src.core.exceptions import ValidationFailedError
from src.database.models import FaceVerification, User, VerificationStatus
from src.modules.face_verification.provider import run_liveness_and_match

# The selfie becomes the profile photo. It is stored in the database (media
# table, served at /media/<id>) - see modules/media/service.py.


async def submit_verification(
    db: AsyncSession,
    user: User,
    consent_given: bool,
    selfie_bytes: bytes,
) -> FaceVerification:
    if not consent_given:
        raise ValidationFailedError("Consent is required before capturing or processing a selfie.")

    # OpenCV check BEFORE anything is saved: one real human face, well framed,
    # good light, sharp. A failing selfie is rejected and nothing is stored.
    import asyncio

    from src.modules.face_verification.quality import analyze

    quality = await asyncio.to_thread(analyze, selfie_bytes)
    if not quality["passed"]:
        raise ValidationFailedError(f"Selfie not accepted: {quality['message']}")

    result = await run_liveness_and_match(selfie_bytes, profile_photo_bytes=None)

    fv = user.face_verification
    if fv is None:
        fv = FaceVerification(user_id=user.id)
        db.add(fv)

    fv.provider = "stub-provider"
    fv.provider_reference = result.provider_reference
    fv.liveness_status = result.liveness_status
    fv.selfie_match_status = result.selfie_match_status
    fv.verification_status = result.overall_status
    fv.failure_reason_code = result.failure_reason_code
    fv.consent_at = datetime.now(timezone.utc)
    if result.overall_status == VerificationStatus.VERIFIED:
        fv.verified_at = datetime.now(timezone.utc)

    # The selfie the person just took IS their profile photo — save it to
    # disk and point the user record at it, regardless of what the
    # verification outcome turns out to be. Submitting a selfie for review
    # is itself a real, completed step (same as the "photo pending review"
    # flow on Tinder/Bumble's verified-badge feature) — it shouldn't leave
    # the profile looking untouched while it's blank/avatar-only.
    # Stored in the database (media collection) so it survives deploys/restarts.
    from src.modules.media.service import save_image

    user.profile_photo_key = await save_image(db, user.id, selfie_bytes, replaces=user.profile_photo_key)

    # Profile completeness: DOB/gender/bio were filled in during the
    # earlier profile-setup step, and now a selfie has been submitted.
    # Re-check (and persist) completeness here — not just at
    # profiles/service.py:update_profile time — because that step runs
    # BEFORE face verification in the signup flow, so profile_complete
    # was always False at that point and never got revisited.
    user.profile_complete = (
        user.date_of_birth is not None
        and user.gender is not None
        and fv.verification_status
        in (VerificationStatus.VERIFIED, VerificationStatus.MANUAL_REVIEW)
    )

    await db.commit()
    await db.refresh(fv)
    return fv
