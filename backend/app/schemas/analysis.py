from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class DecisionExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: str = Field(min_length=1)
    evidence_text: str = Field(min_length=1)
    confidence: Literal["high", "medium", "low"]
    speaker_name: str | None = None
    speaker_attribution_status: Literal["identified", "unknown", "ambiguous"] = "unknown"

    @field_validator("decision", "evidence_text")
    @classmethod
    def require_non_blank_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Text must not be blank")
        return normalized


class ActionItemExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str = Field(min_length=1)
    owner: str | None
    due_date: date | None
    due_date_text: str | None
    deadline_text: str | None = None
    deadline_certainty: Literal["explicit", "resolved", "ambiguous", "none"] = "none"
    evidence_text: str = Field(min_length=1)
    confidence: Literal["high", "medium", "low"]
    speaker_name: str | None = None
    speaker_attribution_status: Literal["identified", "unknown", "ambiguous"] = "unknown"

    @field_validator("description", "evidence_text")
    @classmethod
    def require_non_blank_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Text must not be blank")
        return normalized

    @field_validator("owner", "due_date_text")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None


class MeetingAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str
    decisions: list[DecisionExtraction]
    action_items: list[ActionItemExtraction]

    @field_validator("summary")
    @classmethod
    def require_summary_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Summary must not be blank")
        return normalized
