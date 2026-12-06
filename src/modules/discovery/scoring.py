"""
Matching engine — shared by the swipe deck, profile view and the
"someone new who matches you joined" notifications.

eligible(a, b)        hard filters, checked BOTH ways (age range, who-you're-
                      interested-in, distance limit, paused profiles).
compatibility(a, b)   0-100 score + human-readable reasons. Weights:

    relationship intention   25   (same goal = full, related goals = partial)
    shared interests         20   (Jaccard overlap)
    shared values            15
    communication style      10
    lifestyle                10   (drinking / smoking / exercise closeness)
    distance                 10
    conflict style            5
    language                  5
                            ---
                            100

Missing answers on either side get neutral partial credit, so an
unanswered question never zeroes someone out.
"""
import math
from datetime import date

from src.database.models import User

NEUTRAL = 0.4

_INTENTION_RELATED = {
    frozenset({"LONG_TERM", "MARRIAGE"}): 0.75,
    frozenset({"LONG_TERM", "FIGURING_OUT"}): 0.4,
    frozenset({"CASUAL", "FIGURING_OUT"}): 0.5,
    frozenset({"FRIENDSHIP", "FIGURING_OUT"}): 0.4,
    frozenset({"LONG_TERM", "LONG_TERM_OPEN_SHORT"}): 0.8,
    frozenset({"LONG_TERM_OPEN_SHORT", "SHORT_TERM_OPEN_LONG"}): 0.7,
    frozenset({"SHORT_TERM_OPEN_LONG", "CASUAL"}): 0.7,
    frozenset({"SHORT_TERM_OPEN_LONG", "FIGURING_OUT"}): 0.6,
    frozenset({"LONG_TERM_OPEN_SHORT", "FIGURING_OUT"}): 0.5,
    frozenset({"COMPANIONSHIP", "LONG_TERM"}): 0.6,
    frozenset({"COMPANIONSHIP", "FRIENDSHIP"}): 0.6,
}
_DRINK_ORDER = {"NEVER": 0, "RARELY": 1, "SOCIALLY": 2, "REGULARLY": 3}
_EXERCISE_ORDER = {"RARELY": 0, "OCCASIONALLY": 1, "FEW_TIMES_A_WEEK": 2, "DAILY": 3}
_SMOKE_GROUP = {"NON_SMOKER": 0, "TRYING_TO_QUIT": 1, "OCCASIONALLY": 1, "REGULAR_SMOKER": 2}


def age_of(dob: str | None) -> int | None:
    if not dob:
        return None
    try:
        d = date.fromisoformat(dob)
    except ValueError:
        return None
    today = date.today()
    return today.year - d.year - ((today.month, today.day) < (d.month, d.day))


def distance_km(a: User, b: User) -> float | None:
    if None in (a.latitude, a.longitude, b.latitude, b.longitude):
        return None
    lat1, lon1, lat2, lon2 = map(math.radians, (a.latitude, a.longitude, b.latitude, b.longitude))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


def _gender_ok(interested_in: str | None, gender: str | None) -> bool:
    """Interested in MEN -> only men, WOMEN -> only women, EVERYONE -> all.
    Strict: someone who hasn't set their gender isn't shown to a person who
    asked for a specific gender."""
    if not interested_in or interested_in == "EVERYONE":
        return True
    wanted = {"MEN": "male", "WOMEN": "female"}.get(interested_in)
    if wanted is None:
        return True
    return bool(gender) and gender.strip().lower() == wanted


def _age_ok(viewer: User, other: User, tolerance: float = 0.0) -> bool:
    """Is other's age inside viewer's range? tolerance=0.2 widens the range
    by 20% on both ends (18-35 -> 18-42), for people "close to" the range."""
    age = age_of(other.date_of_birth)
    if age is None:
        return True
    lo, hi = (viewer.preferred_min_age or 18), (viewer.preferred_max_age or 100)
    if tolerance:
        lo, hi = max(18, int(lo * (1 - tolerance))), int(round(hi * (1 + tolerance)))
    return lo <= age <= hi


def age_in_range(viewer: User, other: User) -> bool:
    return _age_ok(viewer, other)


def within_distance(a: User, b: User) -> bool:
    d = distance_km(a, b)
    return d is None or (d <= (a.max_distance_km or 10_000) and d <= (b.max_distance_km or 10_000))


def eligible(a: User, b: User, *, check_distance: bool = True, mutual_age: bool = True,
             age_tolerance: float = 0.0) -> bool:
    """Would a and b want to see each other? Gender is checked both ways.
    check_distance=False treats the distance limit as a soft preference
    (used when nearby people run out - see discovery.get_deck).
    mutual_age=False applies only a's own age range: the Discover deck shows
    everyone inside the viewer's chosen range (e.g. 18-31 -> up to 31)."""
    from src.config import get_settings

    if a.id == b.id or b.is_paused or a.is_paused:
        return False
    if not b.profile_complete and not get_settings().discovery_show_incomplete:
        return False
    if not (_gender_ok(a.interested_in, b.gender) and _gender_ok(b.interested_in, a.gender)):
        return False
    if not _age_ok(a, b, age_tolerance) or (mutual_age and not _age_ok(b, a)):
        return False
    if check_distance and not within_distance(a, b):
        return False
    return True


def _jaccard(x: set, y: set) -> float | None:
    if not x or not y:
        return None
    return len(x & y) / len(x | y)


def _val(mp, attr):
    v = getattr(mp, attr, None) if mp else None
    return v.value if hasattr(v, "value") else v


def compatibility(a: User, b: User) -> tuple[int, list[str]]:
    from src.modules.matching.service import (
        _INTEREST_LABELS,
        _RELATIONSHIP_INTENTION_LABELS,
        _VALUE_QUALITY_LABELS,
    )

    score = 0.0
    reasons: list[str] = []
    ma, mb = a.matching_profile, b.matching_profile

    # Relationship intention (25)
    ia, ib = _val(ma, "relationship_intention"), _val(mb, "relationship_intention")
    if ia and ib:
        if ia == ib:
            score += 25
            label = next((v for k, v in _RELATIONSHIP_INTENTION_LABELS.items() if k.value == ia), ia)
            reasons.append(f"Both looking for {label.lower()}")
        else:
            score += 25 * _INTENTION_RELATED.get(frozenset({ia, ib}), 0.1)
    else:
        score += 25 * NEUTRAL

    # Interests (20)
    sa = {i.interest for i in a.interests}
    sb = {i.interest for i in b.interests}
    j = _jaccard(sa, sb)
    score += 20 * (NEUTRAL if j is None else min(1.0, j * 1.6))
    shared = [_INTEREST_LABELS.get(i, str(i)) for i in sa & sb]
    if shared:
        reasons.append("You both love " + ", ".join(shared[:3]))

    # Values (15)
    va = {q.quality for q in a.value_qualities}
    vb = {q.quality for q in b.value_qualities}
    j = _jaccard(va, vb)
    score += 15 * (NEUTRAL if j is None else min(1.0, j * 1.6))
    shared_v = [_VALUE_QUALITY_LABELS.get(v, str(v)) for v in va & vb]
    if shared_v:
        reasons.append("You both value " + ", ".join(shared_v[:2]).lower())

    # Communication (10)
    ca = {c.style for c in a.communication_styles}
    cb = {c.style for c in b.communication_styles}
    j = _jaccard(ca, cb)
    score += 10 * (NEUTRAL if j is None else min(1.0, j * 1.5))
    if ca & cb:
        reasons.append("Similar communication style")

    # Lifestyle (10): drinking 4, smoking 3, exercise 3
    da, db_ = _val(ma, "drinking"), _val(mb, "drinking")
    if da in _DRINK_ORDER and db_ in _DRINK_ORDER:
        score += max(0.0, 4 - 1.5 * abs(_DRINK_ORDER[da] - _DRINK_ORDER[db_]))
    else:
        score += 4 * NEUTRAL
    sa_, sb_ = _val(ma, "smoking"), _val(mb, "smoking")
    if sa_ in _SMOKE_GROUP and sb_ in _SMOKE_GROUP:
        score += max(0.0, 3 - 1.5 * abs(_SMOKE_GROUP[sa_] - _SMOKE_GROUP[sb_]))
    else:
        score += 3 * NEUTRAL
    ea, eb = _val(ma, "exercise_frequency"), _val(mb, "exercise_frequency")
    if ea in _EXERCISE_ORDER and eb in _EXERCISE_ORDER:
        score += max(0.0, 3 - abs(_EXERCISE_ORDER[ea] - _EXERCISE_ORDER[eb]))
        if ea == eb and ea in ("DAILY", "FEW_TIMES_A_WEEK"):
            reasons.append("Both love staying active")
    else:
        score += 3 * NEUTRAL

    # Distance (10)
    d = distance_km(a, b)
    if d is None:
        score += 10 * NEUTRAL
    else:
        score += 10 if d <= 5 else 8 if d <= 15 else 6 if d <= 30 else 4 if d <= 60 else 2 if d <= 120 else 0
        if d <= 15:
            reasons.append("Lives close to you")

    # Conflict style (5)
    fa, fb = _val(ma, "conflict_style"), _val(mb, "conflict_style")
    if fa and fb:
        score += 5 if fa == fb else 1.5
    else:
        score += 5 * NEUTRAL

    # Language (5)
    if a.language and b.language:
        if a.language == b.language:
            score += 5
            reasons.append(f"Both speak {a.language}")
    else:
        score += 5 * NEUTRAL

    return max(1, min(99, round(score))), reasons[:4]
