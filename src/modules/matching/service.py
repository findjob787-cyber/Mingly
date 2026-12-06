import json

from src.database.orm import delete
from src.database.orm import AsyncSession

from src.core.exceptions import ValidationFailedError
from src.database.models import (
    CommunicationStyle,
    ConflictStyle,
    DrinkingHabit,
    ExerciseFrequency,
    InterestTopic,
    MatchingProfile,
    RelationshipIntention,
    SmokingHabit,
    User,
    UserCommunicationStyle,
    UserInterest,
    UserValueQuality,
    ValueQuality,
)
from src.modules.matching.schemas import (
    FIELD_KEYS,
    MAX_CUSTOM_INTERESTS,
    STEP_FIELDS,
    STEP_KEYS,
    MatchingOptionsOut,
    MatchingProfileIn,
    MatchingProfileOut,
    WizardStateOut,
    WizardStepSaveIn,
    WizardStepSaveOut,
)

# Human-readable labels for each enum value — straight from the product
# spec's "Information / UI elements" lists for each onboarding question.
_RELATIONSHIP_INTENTION_LABELS = {
    RelationshipIntention.LONG_TERM: "Long-term relationship",
    RelationshipIntention.MARRIAGE: "Marriage",
    RelationshipIntention.CASUAL: "Casual dating",
    RelationshipIntention.FRIENDSHIP: "Friendship",
    RelationshipIntention.LONG_TERM_OPEN_SHORT: "Long-term, open to short",
    RelationshipIntention.SHORT_TERM_OPEN_LONG: "Short-term, open to long",
    RelationshipIntention.COMPANIONSHIP: "Companionship",
    RelationshipIntention.FIGURING_OUT: "Still figuring it out",
    RelationshipIntention.OTHER: "Other",
}
_CONFLICT_STYLE_LABELS = {
    ConflictStyle.TALK_CALMLY: "Talk calmly in the moment",
    ConflictStyle.SHORT_BREAK_THEN_TALK: "Take a short break, then talk",
    ConflictStyle.WRITE_THOUGHTS_FIRST: "Write my thoughts first",
    ConflictStyle.NEED_TIME_TO_PROCESS: "Need time to process",
    ConflictStyle.STILL_LEARNING: "Still learning",
}
_DRINKING_LABELS = {
    DrinkingHabit.NEVER: "Never",
    DrinkingHabit.RARELY: "Rarely",
    DrinkingHabit.SOCIALLY: "Socially",
    DrinkingHabit.REGULARLY: "Regularly",
    DrinkingHabit.PREFER_NOT_TO_SAY: "Prefer not to say",
}
_SMOKING_LABELS = {
    SmokingHabit.NON_SMOKER: "Non-smoker",
    SmokingHabit.OCCASIONALLY: "Occasionally",
    SmokingHabit.REGULAR_SMOKER: "Regular smoker",
    SmokingHabit.TRYING_TO_QUIT: "Trying to quit",
    SmokingHabit.PREFER_NOT_TO_SAY: "Prefer not to say",
}
_EXERCISE_LABELS = {
    ExerciseFrequency.DAILY: "Daily",
    ExerciseFrequency.FEW_TIMES_A_WEEK: "A few times a week",
    ExerciseFrequency.OCCASIONALLY: "Occasionally",
    ExerciseFrequency.RARELY: "Rarely",
}
_COMMUNICATION_STYLE_LABELS = {
    CommunicationStyle.FREQUENT_CHECK_INS: "Frequent check-ins",
    CommunicationStyle.THOUGHTFUL_MESSAGES: "Occasional thoughtful messages",
    CommunicationStyle.VOICE_CALLS: "Voice / calls",
    CommunicationStyle.FACE_TO_FACE: "Face-to-face conversations",
    CommunicationStyle.SPACE_DURING_BUSY_PERIODS: "Space during busy periods",
}
_VALUE_QUALITY_LABELS = {
    ValueQuality.HONESTY: "Honesty",
    ValueQuality.KINDNESS: "Kindness",
    ValueQuality.HUMOUR: "Humour",
    ValueQuality.RELIABILITY: "Reliability",
    ValueQuality.CURIOSITY: "Curiosity",
    ValueQuality.EMOTIONAL_AVAILABILITY: "Emotional availability",
    ValueQuality.INDEPENDENCE: "Independence",
    ValueQuality.FAMILY_ORIENTATION: "Family orientation",
}
_INTEREST_LABELS = {
    InterestTopic.TRAVEL: "Travel",
    InterestTopic.FOOD: "Food",
    InterestTopic.MUSIC: "Music",
    InterestTopic.MOVIES: "Movies",
    InterestTopic.SPORTS: "Sports",
    InterestTopic.BOOKS: "Books",
    InterestTopic.GAMING: "Gaming",
    InterestTopic.TECHNOLOGY: "Technology",
    InterestTopic.NATURE: "Nature",
    InterestTopic.ART: "Art",
    InterestTopic.FITNESS: "Fitness",
    InterestTopic.VOLUNTEERING: "Volunteering",
}
# These two aren't DB enums (User.interested_in / education_level are plain
# String columns) — just a fixed, validated code/label catalogue like the
# enum-backed ones above.
_INTERESTED_IN_LABELS = {
    "MEN": "Men",
    "WOMEN": "Women",
    "EVERYONE": "Everyone",
}
_EDUCATION_LEVEL_LABELS = {
    "HIGH_SCHOOL": "High school",
    "DIPLOMA": "Diploma / ITI",
    "BACHELORS": "Bachelor's degree",
    "MASTERS": "Master's degree",
    "MBA": "MBA",
    "PROFESSIONAL": "Professional (CA / MBBS / LLB...)",
    "DOCTORATE": "Doctorate / PhD",
    "STUDYING": "Currently studying",
    "SELF_TAUGHT": "Self-taught",
    "OTHER": "Other",
}


def custom_interests_of(mp) -> list[str]:
    """The user's own typed interests (stored as a JSON array)."""
    raw = getattr(mp, "custom_interests", None) if mp else None
    if not raw:
        return []
    try:
        items = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return [str(i) for i in items if str(i).strip()][:MAX_CUSTOM_INTERESTS]


def _clean_custom_interests(items) -> list[str]:
    out: list[str] = []
    for item in items or []:
        text = " ".join(str(item).split())[:40]
        if text and text.lower() not in {o.lower() for o in out}:
            out.append(text)
    return out[:MAX_CUSTOM_INTERESTS]


def intention_label(mp) -> str | None:
    """Display label for a relationship intention ("Other" shows the typed text)."""
    if not mp or not mp.relationship_intention:
        return None
    if mp.relationship_intention == RelationshipIntention.OTHER and mp.relationship_note:
        return mp.relationship_note
    return _RELATIONSHIP_INTENTION_LABELS.get(mp.relationship_intention)


def education_label(user) -> str | None:
    if not user.education_level:
        return None
    if user.education_level == "OTHER" and user.education_note:
        return user.education_note
    return _EDUCATION_LEVEL_LABELS.get(user.education_level, user.education_level)


def _options(labels: dict) -> list[dict]:
    return [
        {"code": (code.value if hasattr(code, "value") else code), "label": label}
        for code, label in labels.items()
    ]


def get_options() -> MatchingOptionsOut:
    return MatchingOptionsOut(
        interested_in=_options(_INTERESTED_IN_LABELS),
        relationship_intentions=_options(_RELATIONSHIP_INTENTION_LABELS),
        conflict_styles=_options(_CONFLICT_STYLE_LABELS),
        drinking_habits=_options(_DRINKING_LABELS),
        smoking_habits=_options(_SMOKING_LABELS),
        exercise_frequencies=_options(_EXERCISE_LABELS),
        communication_styles=_options(_COMMUNICATION_STYLE_LABELS),
        value_qualities=_options(_VALUE_QUALITY_LABELS),
        interests=_options(_INTEREST_LABELS),
        education_levels=_options(_EDUCATION_LEVEL_LABELS),
    )


def _coerce_enum(enum_cls, value: str | None, field_name: str):
    if value is None or value == "":
        return None
    try:
        return enum_cls(value)
    except ValueError as exc:
        raise ValidationFailedError(f"'{value}' isn't a valid {field_name}.") from exc


def _coerce_code(labels: dict, value: str | None, field_name: str) -> str | None:
    if value is None or value == "":
        return None
    if value not in labels:
        raise ValidationFailedError(f"'{value}' isn't a valid {field_name}.")
    return value


async def get_matching_profile(db: AsyncSession, user: User) -> MatchingProfileOut:
    mp = user.matching_profile
    return MatchingProfileOut(
        relationship_intention=mp.relationship_intention.value if mp and mp.relationship_intention else None,
        conflict_style=mp.conflict_style.value if mp and mp.conflict_style else None,
        drinking=mp.drinking.value if mp and mp.drinking else None,
        smoking=mp.smoking.value if mp and mp.smoking else None,
        exercise_frequency=mp.exercise_frequency.value if mp and mp.exercise_frequency else None,
        long_term_goal_note=mp.long_term_goal_note if mp else None,
        communication_styles=[c.style.value for c in user.communication_styles],
        value_qualities=[q.quality.value for q in user.value_qualities],
        interests=[i.interest.value for i in user.interests],
        relationship_note=mp.relationship_note if mp else None,
        custom_interests=custom_interests_of(mp),
    )


async def update_matching_profile(
    db: AsyncSession, user: User, payload: MatchingProfileIn
) -> MatchingProfileOut:
    """Bulk save — used by the legacy single-page /profile/matching screen."""
    mp = user.matching_profile
    if mp is None:
        mp = MatchingProfile(user_id=user.id)
        db.add(mp)

    mp.relationship_intention = _coerce_enum(
        RelationshipIntention, payload.relationship_intention, "relationship intention"
    )
    mp.conflict_style = _coerce_enum(ConflictStyle, payload.conflict_style, "conflict style")
    mp.drinking = _coerce_enum(DrinkingHabit, payload.drinking, "drinking habit")
    mp.smoking = _coerce_enum(SmokingHabit, payload.smoking, "smoking habit")
    mp.exercise_frequency = _coerce_enum(
        ExerciseFrequency, payload.exercise_frequency, "exercise frequency"
    )
    mp.long_term_goal_note = payload.long_term_goal_note

    await _replace_multiselect(db, user.id, UserCommunicationStyle, "style", CommunicationStyle, payload.communication_styles, "communication style")
    await _replace_multiselect(db, user.id, UserValueQuality, "quality", ValueQuality, payload.value_qualities, "value/quality")
    await _replace_multiselect(db, user.id, UserInterest, "interest", InterestTopic, payload.interests, "interest")

    await db.commit()
    await db.refresh(user, attribute_names=["matching_profile", "communication_styles", "value_qualities", "interests"])
    return await get_matching_profile(db, user)


async def _replace_multiselect(db, user_id, model, column_name, enum_cls, codes, field_name):
    """Delete-then-reinsert the full set for one multi-select join table —
    these lists are tiny (at most ~12 rows), so there's no real cost to
    replacing the whole set rather than diffing it."""
    await db.execute(delete(model).where(model.user_id == user_id))
    for code in dict.fromkeys(codes or []):  # de-dupe, keep order
        db.add(model(user_id=user_id, **{column_name: _coerce_enum(enum_cls, code, field_name)}))


# --------------------------------------------------------------------------
# Step-by-step onboarding wizard — one question (or small cluster) per
# screen, matching the product spec's onboarding UX rules: progress
# indicator, Back/Continue/Skip, autosave per step, resumable via
# User.onboarding_step. See STEP_KEYS in schemas.py for the fixed order.
# --------------------------------------------------------------------------
async def get_wizard_state(db: AsyncSession, user: User) -> WizardStateOut:
    profile = await get_matching_profile(db, user)
    return WizardStateOut(
        onboarding_step=user.onboarding_step,
        total_steps=len(STEP_KEYS),
        step_keys=STEP_KEYS,
        interested_in=user.interested_in,
        education_level=user.education_level,
        education_note=user.education_note,
        work_title=user.work_title,
        work_company=user.work_company,
        profile=profile,
    )


async def save_wizard_step(db: AsyncSession, user: User, payload: WizardStepSaveIn) -> WizardStepSaveOut:
    if payload.step_key in STEP_KEYS:
        step_index = STEP_KEYS.index(payload.step_key)
        if not payload.skipped:
            answers = payload.value if isinstance(payload.value, dict) else {}
            for field in STEP_FIELDS[payload.step_key]:
                if field in answers:
                    await _save_step_value(db, user, field, answers[field])
    elif payload.step_key in FIELD_KEYS:
        # A single question saved on its own.
        step_index = next(i for i, k in enumerate(STEP_KEYS) if payload.step_key in STEP_FIELDS[k])
        if not payload.skipped:
            await _save_step_value(db, user, payload.step_key, payload.value)
    else:
        raise ValidationFailedError(f"'{payload.step_key}' isn't a known onboarding step.")

    # Resume support: never move onboarding_step backwards (e.g. if the
    # person goes Back and re-saves an earlier page).
    user.onboarding_step = max(user.onboarding_step or 0, step_index + 1)
    await db.commit()

    next_step_index = step_index + 1 if step_index + 1 < len(STEP_KEYS) else None
    return WizardStepSaveOut(onboarding_step=user.onboarding_step, next_step_index=next_step_index)


def _code_and_note(value) -> tuple[str | None, str | None]:
    """Accepts "CODE" or {"code": "CODE", "note": "typed text"}."""
    if isinstance(value, dict):
        note = " ".join(str(value.get("note") or "").split())[:100] or None
        return value.get("code"), note
    return value, None


async def _save_step_value(db: AsyncSession, user: User, step_key: str, value) -> None:
    mp = user.matching_profile
    if mp is None and step_key not in ("interested_in", "education", "work"):
        mp = MatchingProfile(user_id=user.id)
        db.add(mp)
        user.matching_profile = mp

    if step_key == "interested_in":
        user.interested_in = _coerce_code(_INTERESTED_IN_LABELS, value, "interested-in option")

    elif step_key == "relationship_intention":
        code, note = _code_and_note(value)
        mp.relationship_intention = _coerce_enum(RelationshipIntention, code, "relationship intention")
        mp.relationship_note = note if mp.relationship_intention == RelationshipIntention.OTHER else None

    elif step_key == "lifestyle_routine":
        mp.exercise_frequency = _coerce_enum(ExerciseFrequency, value, "exercise frequency")

    elif step_key == "lifestyle_substance":
        value = value or {}
        mp.drinking = _coerce_enum(DrinkingHabit, value.get("drinking"), "drinking habit")
        mp.smoking = _coerce_enum(SmokingHabit, value.get("smoking"), "smoking habit")

    elif step_key == "communication_style":
        await _replace_multiselect(db, user.id, UserCommunicationStyle, "style", CommunicationStyle, value or [], "communication style")

    elif step_key == "conflict_style":
        mp.conflict_style = _coerce_enum(ConflictStyle, value, "conflict style")

    elif step_key == "values_qualities":
        codes = list((value or []))[:8]
        await _replace_multiselect(db, user.id, UserValueQuality, "quality", ValueQuality, codes, "value/quality")

    elif step_key == "interests":
        if isinstance(value, dict):
            codes, custom = value.get("codes") or [], value.get("custom") or []
        else:
            codes, custom = value or [], []
        await _replace_multiselect(db, user.id, UserInterest, "interest", InterestTopic, list(codes)[:12], "interest")
        cleaned = _clean_custom_interests(custom)
        mp.custom_interests = json.dumps(cleaned) if cleaned else None

    elif step_key == "long_term_goal":
        mp.long_term_goal_note = (value or "").strip()[:300] or None

    elif step_key == "education":
        code, note = _code_and_note(value)
        user.education_level = _coerce_code(_EDUCATION_LEVEL_LABELS, code, "education level")
        user.education_note = note if user.education_level == "OTHER" else None

    elif step_key == "work":
        value = value or {}
        user.work_title = (value.get("work_title") or "").strip()[:100] or None
        user.work_company = (value.get("work_company") or "").strip()[:100] or None
