"""
Face verification provider adapter.

Swap this stub for a real liveness/selfie-match vendor (Entrust, Docusign ID,
etc). The adapter boundary matters: this app's own database must NEVER build
a searchable store of facial embeddings — only the provider's status +
reference id gets persisted (see database/models.py: FaceVerification).
"""
from dataclasses import dataclass

from src.database.models import VerificationStatus


@dataclass
class ProviderResult:
    provider_reference: str
    liveness_status: VerificationStatus
    selfie_match_status: VerificationStatus
    overall_status: VerificationStatus
    failure_reason_code: str | None = None


async def run_liveness_and_match(selfie_bytes: bytes, profile_photo_bytes: bytes | None) -> ProviderResult:
    """
    Stub implementation — always returns PENDING so the app forces a
    MANUAL_REVIEW path until a real provider is wired in. Replace the body
    of this function with an actual API call; never fake a VERIFIED result.
    """
    import uuid

    return ProviderResult(
        provider_reference=f"stub-{uuid.uuid4().hex[:12]}",
        liveness_status=VerificationStatus.MANUAL_REVIEW,
        selfie_match_status=VerificationStatus.MANUAL_REVIEW,
        overall_status=VerificationStatus.MANUAL_REVIEW,
        failure_reason_code="PROVIDER_NOT_CONFIGURED",
    )
