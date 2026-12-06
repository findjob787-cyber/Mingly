"""
Number-plate OCR + format validation.

Important distinctions kept straight on purpose (per the product spec):
  - OCR reads the plate (extract_plate_text). This stub never guesses a
    plate it didn't actually "see" — wire in YOLO + PaddleOCR here.
  - A regex only checks that the STRUCTURE looks like a valid plate for a
    supported format. It says nothing about whether the plate is real.
  - Neither step claims the vehicle belongs to the uploading user. Ownership
    verification is a separate, authorized process (RTO/vendor API) that
    this stub does not perform — verification_status stays PENDING until
    a real check is wired in.
"""
import re
from dataclasses import dataclass

# A handful of common Indian plate formats (old + new + BH series). Extend
# rather than replace — don't hardcode a single state/format.
PLATE_FORMATS = [
    re.compile(r"^[A-Z]{2}\d{2}[A-Z]{1,2}\d{4}$"),       # e.g. MH12AB1234
    re.compile(r"^\d{2}BH\d{4}[A-Z]{2}$"),                # e.g. 22BH1234AB (BH series)
    re.compile(r"^[A-Z]{2}\d{1,2}[A-Z]{0,3}\d{1,4}$"),    # looser legacy fallback
]


@dataclass
class OCRResult:
    raw_text: str
    normalized: str
    confidence: int  # 0-100
    format_valid: bool


def normalize_plate(raw_text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", raw_text.upper())


def is_valid_format(plate: str) -> bool:
    return any(pattern.match(plate) for pattern in PLATE_FORMATS)


async def extract_plate_text(image_bytes: bytes) -> OCRResult:
    """
    Stub OCR. Replace with an actual pipeline:
      1. OpenCV: image quality check (blur/glare/crop)
      2. YOLO: locate the plate region
      3. PaddleOCR: read the text out of that region
    This stub refuses to invent a plate number from nothing — it reports a
    low-confidence, format-invalid empty read so the API tells the caller
    to upload a clearer photo rather than lying about having read something.
    """
    if not image_bytes:
        return OCRResult(raw_text="", normalized="", confidence=0, format_valid=False)

    # No real OCR engine wired up — flag it rather than fabricate a result.
    return OCRResult(raw_text="", normalized="", confidence=0, format_valid=False)
