from typing import Any

from pydantic import BaseModel, Field

# Onboarding wizard pages (templates/onboarding_step.html +
# static/js/pages/onboarding_step.js). Short questions are grouped so the
# whole wizard is 6 screens instead of 12. Index in STEP_KEYS IS the page
# number used in the /profile/onboarding/{step} URL and in
# User.onboarding_step (resume support).
STEP_FIELDS: dict[str, list[str]] = {
    "match_basics": ["interested_in", "relationship_intention"],
    "lifestyle": ["lifestyle_routine", "lifestyle_substance"],
    "communication": ["communication_style", "conflict_style"],
    "values_interests": ["values_qualities", "interests"],
    "background": ["education", "work", "long_term_goal"],
    "preview": [],
}
STEP_KEYS = list(STEP_FIELDS)
# Every individual question key (still accepted on its own by /step).
FIELD_KEYS = [f for fields in STEP_FIELDS.values() for f in fields]

MAX_CUSTOM_INTERESTS = 5


class MatchingProfileIn(BaseModel):
    """
    Bulk save of every matching-question answer at once — used by the
    legacy single-page /profile/matching screen. The step-by-step wizard
    (/profile/onboarding/<n>) saves one field at a time instead, via
    WizardStepSaveIn below, but both write through to the same tables.
    """
    relationship_intention: str | None = None
    conflict_style: str | None = None
    drinking: str | None = None
    smoking: str | None = None
    exercise_frequency: str | None = None
    long_term_goal_note: str | None = Field(default=None, max_length=300)
    communication_styles: list[str] = Field(default_factory=list)
    value_qualities: list[str] = Field(default_factory=list, max_length=8)
    interests: list[str] = Field(default_factory=list, max_length=12)


class MatchingProfileOut(BaseModel):
    relationship_intention: str | None
    conflict_style: str | None
    drinking: str | None
    smoking: str | None
    exercise_frequency: str | None
    long_term_goal_note: str | None
    communication_styles: list[str]
    value_qualities: list[str]
    interests: list[str]
    relationship_note: str | None = None
    custom_interests: list[str] = []


class MatchingOptionsOut(BaseModel):
    """The fixed catalogues the frontend renders as choices — kept server
    side (not hardcoded twice in JS) so the options shown always match
    what the backend enums actually accept."""
    interested_in: list[dict]
    relationship_intentions: list[dict]
    conflict_styles: list[dict]
    drinking_habits: list[dict]
    smoking_habits: list[dict]
    exercise_frequencies: list[dict]
    communication_styles: list[dict]
    value_qualities: list[dict]
    interests: list[dict]
    education_levels: list[dict]


class WizardStepSaveIn(BaseModel):
    """
    One wizard page's answers. `step_key` is a page key from STEP_KEYS and
    `value` is a dict {question_key: answer} for the questions on that page
    (a single question key from FIELD_KEYS with its bare answer also works).
    Answer shapes per question:
      - interested_in, lifestyle_routine, conflict_style: code string
      - relationship_intention: code string, or {"code", "note"} where note
        is the free text typed for "Other"
      - education: code string, or {"code", "note"}
      - communication_style, values_qualities: list of codes
      - interests: list of codes, or {"codes": [...], "custom": [<=5 strings]}
      - lifestyle_substance: {"drinking": code, "smoking": code}
      - work: {"work_title": str, "work_company": str}
      - long_term_goal: free text
    skipped=True saves nothing but still advances onboarding_step.
    """
    step_key: str
    value: Any = None
    skipped: bool = False


class WizardStepSaveOut(BaseModel):
    onboarding_step: int
    next_step_index: int | None  # None once the final (preview) step is saved


class WizardStateOut(BaseModel):
    """Everything onboarding_step.js needs to render the current step and
    know where to resume from."""
    onboarding_step: int
    total_steps: int
    step_keys: list[str]
    interested_in: str | None
    education_level: str | None
    education_note: str | None = None
    work_title: str | None
    work_company: str | None
    profile: MatchingProfileOut
