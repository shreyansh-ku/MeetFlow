from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ComparisonType = Literal[
    "possible_deadline_change",
    "possible_owner_change",
    "possible_scope_change",
    "possible_conflict",
    "possible_duplicate",
    "possibly_related",
    "reaffirmation",
    "unclear",
]


class ComparisonEvidence(BaseModel):
    meeting_id: str
    meeting_title: str
    meeting_date: date | None
    item_type: Literal["decision", "action_item"]
    description: str
    speaker_name: str | None = None
    speaker_attribution_status: Literal["identified", "unknown", "ambiguous"] = "unknown"
    owner: str | None
    due_date: date | None
    due_date_text: str | None
    deadline_text: str | None = None
    deadline_certainty: Literal["explicit", "resolved", "ambiguous", "none"] = "none"
    evidence_text: str


class MeetingComparison(BaseModel):
    id: str
    comparison_type: ComparisonType
    explanation: str
    uncertainty: str
    review_decision: Literal["pending", "keep_earlier", "accept_new", "review_later"] = "pending"
    current: ComparisonEvidence
    earlier: ComparisonEvidence


class MeetingComparisonsResponse(BaseModel):
    status: Literal["not_started", "processing", "completed", "failed"]
    items: list[MeetingComparison]
    earlier_meetings_count: int = 0
    analyzed_earlier_meetings_count: int = 0


class ComparisonClassification(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_item_id: str
    earlier_item_id: str
    comparison_type: ComparisonType
    explanation: str = Field(min_length=1)
    uncertainty: str = Field(min_length=1)

    @field_validator("explanation", "uncertainty")
    @classmethod
    def require_non_blank_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Text must not be blank")
        return normalized


class ComparisonAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comparisons: list[ComparisonClassification]


class ComparisonReviewDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["keep_earlier", "accept_new", "review_later"]
