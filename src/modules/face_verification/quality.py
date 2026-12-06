"""
Selfie quality + "is this a real human face" checks, with OpenCV.

Runs on the server, so it can't be skipped from the browser:
  1. one_face  - exactly one face in the picture
  2. human     - eyes found inside the face (a face-shaped object or a blank
                 wall won't pass)
  3. framed    - the face is big enough and roughly centred
  4. light     - the face is neither too dark nor blown out, with contrast
  5. sharp     - the face is in focus (not blurry / not moving)

The face page calls check_frame() on small frames ~every 0.7 s to turn the
checklist green live, and the final selfie must pass the same checks before
anything is saved.

Limits (be honest about them): these are classic OpenCV detectors (Haar
cascades). They check that a clear, real-looking human face is in front of
the camera. They are NOT anti-spoofing: someone could hold up a sharp photo
of a face. True liveness needs a provider (see provider.py).
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

_FACE = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
_FACE_ALT = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_alt2.xml")
_EYES = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_eye_tree_eyeglasses.xml")

WORK_WIDTH = 480          # analyse a small copy: fast (~10-30 ms) and stable
MIN_FACE_RATIO = 0.22     # face width / frame width
MAX_CENTER_OFFSET = 0.22  # face centre may be this far from the frame centre
BRIGHT_MIN, BRIGHT_MAX = 65, 215
CONTRAST_MIN = 22
SHARP_MIN = 40.0          # variance of the Laplacian on the face


@dataclass
class Check:
    key: str
    label: str
    ok: bool
    hint: str

    def as_dict(self) -> dict:
        return {"key": self.key, "label": self.label, "ok": self.ok, "hint": self.hint}


LABELS = {
    "one_face": "One clear face",
    "human": "Real human face (eyes visible)",
    "framed": "Face centred and close",
    "light": "Good lighting",
    "sharp": "Sharp, not blurry",
}


def _decode(data: bytes) -> np.ndarray | None:
    if not data:
        return None
    img = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return None
    h, w = img.shape[:2]
    if w > WORK_WIDTH:
        img = cv2.resize(img, (WORK_WIDTH, int(h * WORK_WIDTH / w)), interpolation=cv2.INTER_AREA)
    return img


def _faces(gray: np.ndarray) -> list[tuple[int, int, int, int]]:
    w = gray.shape[1]
    min_side = max(40, int(w * 0.12))
    found = _FACE.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=6, minSize=(min_side, min_side))
    if len(found) == 0:  # second opinion from a different model
        found = _FACE_ALT.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(min_side, min_side))
    return [tuple(int(v) for v in f) for f in found]


def analyze(data: bytes) -> dict:
    """Returns {"passed": bool, "checks": [...], "message": str, "face": {...} | None}."""
    img = _decode(data)
    if img is None:
        checks = [Check(k, LABELS[k], False, "We couldn't read the camera image.") for k in LABELS]
        return {"passed": False, "checks": [c.as_dict() for c in checks], "message": "We couldn't read the camera image.", "face": None}

    gray = cv2.equalizeHist(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
    raw_gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    H, W = gray.shape[:2]
    faces = _faces(gray)
    checks: list[Check] = []

    # 1. exactly one face
    if len(faces) == 1:
        checks.append(Check("one_face", LABELS["one_face"], True, "Face found."))
    elif not faces:
        checks.append(Check("one_face", LABELS["one_face"], False, "No face found. Look straight at the camera."))
    else:
        checks.append(Check("one_face", LABELS["one_face"], False, "More than one face. Make sure only you are in the picture."))

    face = max(faces, key=lambda f: f[2] * f[3]) if faces else None
    if face is None:
        for k in ("human", "framed", "light", "sharp"):
            checks.append(Check(k, LABELS[k], False, "Waiting for your face."))
        return _result(checks, None, W, H)

    x, y, fw, fh = face
    roi_eq = gray[y:y + fh, x:x + fw]
    roi = raw_gray[y:y + fh, x:x + fw]

    # 2. human: eyes inside the upper part of the face
    upper = roi_eq[: int(fh * 0.6), :]
    eyes = _EYES.detectMultiScale(upper, scaleFactor=1.1, minNeighbors=5,
                                  minSize=(max(12, fw // 10), max(12, fw // 10)))
    checks.append(Check("human", LABELS["human"], len(eyes) >= 1,
                        "Eyes visible." if len(eyes) else "We can't see your eyes. Remove sunglasses and face the camera."))

    # 3. framed: big enough and centred
    ratio = fw / W
    cx, cy = (x + fw / 2) / W, (y + fh / 2) / H
    off = max(abs(cx - 0.5), abs(cy - 0.5))
    if ratio < MIN_FACE_RATIO:
        checks.append(Check("framed", LABELS["framed"], False, "Move a little closer to the camera."))
    elif off > MAX_CENTER_OFFSET:
        checks.append(Check("framed", LABELS["framed"], False, "Center your face inside the circle."))
    else:
        checks.append(Check("framed", LABELS["framed"], True, "Nicely framed."))

    # 4. light on the face
    mean, std = float(roi.mean()), float(roi.std())
    if mean < BRIGHT_MIN:
        checks.append(Check("light", LABELS["light"], False, "Too dark. Face a window or turn on a light."))
    elif mean > BRIGHT_MAX:
        checks.append(Check("light", LABELS["light"], False, "Too bright. Move away from the direct light."))
    elif std < CONTRAST_MIN:
        checks.append(Check("light", LABELS["light"], False, "Too flat. Try more even light on your face."))
    else:
        checks.append(Check("light", LABELS["light"], True, "Lighting looks good."))

    # 5. sharpness on the face
    sharp = float(cv2.Laplacian(roi, cv2.CV_64F).var())
    checks.append(Check("sharp", LABELS["sharp"], sharp >= SHARP_MIN,
                        "Sharp." if sharp >= SHARP_MIN else "A bit blurry. Hold still and clean the camera lens."))

    return _result(checks, (x / W, y / H, fw / W, fh / H), W, H)


def _result(checks: list[Check], box, W: int, H: int) -> dict:
    failing = next((c for c in checks if not c.ok), None)
    return {
        "passed": failing is None,
        "checks": [c.as_dict() for c in checks],
        "message": "All checks passed. Hold still..." if failing is None else failing.hint,
        "face": {"x": round(box[0], 3), "y": round(box[1], 3), "w": round(box[2], 3), "h": round(box[3], 3)} if box else None,
    }


def face_focus(data: bytes) -> tuple[int, int]:
    """Where to centre a crop so the face is never cut: (x%, y%) of the image.

    Small photos are enlarged first (a 120 px wide photo has a ~20 px face),
    then candidates are ranked: a face with visible eyes wins; otherwise the
    highest candidate in the top 60% (heads sit above bodies, so a "face"
    found on knees or a shirt loses); otherwise the largest. No face at all ->
    upper third, where heads usually are. The point is a little above the
    face centre to keep eyes and hair in frame."""
    if not data:
        return 50, 33
    img = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return 50, 33
    H, W = img.shape[:2]
    scale = 640 / min(W, H)
    img = cv2.resize(img, (max(1, int(W * scale)), max(1, int(H * scale))),
                     interpolation=cv2.INTER_CUBIC if scale > 1 else cv2.INTER_AREA)
    gray = cv2.equalizeHist(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
    H, W = gray.shape[:2]
    side = int(min(W, H) * 0.08)
    cands = []  # (has_eyes, center_y, area, x, y, w, h)
    for cascade, neighbors in ((_FACE_ALT, 4), (_FACE, 5)):
        for (x, y, w, h) in cascade.detectMultiScale(gray, scaleFactor=1.08, minNeighbors=neighbors, minSize=(side, side)):
            eyes = _EYES.detectMultiScale(gray[y:y + int(h * 0.6), x:x + w], scaleFactor=1.1, minNeighbors=4,
                                          minSize=(max(8, w // 10), max(8, w // 10)))
            cands.append((len(eyes) > 0, (y + h / 2) / H, w * h, x, y, w, h))
    if not cands:
        return 50, 33
    with_eyes = [c for c in cands if c[0]]
    upper = [c for c in cands if c[1] < 0.6]
    if with_eyes:
        best = max(with_eyes, key=lambda c: c[2])
    elif upper:
        best = min(upper, key=lambda c: c[1])
    else:
        best = max(cands, key=lambda c: c[2])
    _, _, _, x, y, w, h = best
    fx = round(100 * (x + w / 2) / W)
    fy = round(100 * (y + h * 0.42) / H)
    return max(0, min(100, fx)), max(0, min(100, fy))
