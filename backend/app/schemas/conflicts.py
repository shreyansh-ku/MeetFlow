import re
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ConflictClassification = Literal["consistent", "contradicts", "supersedes", "unrelated"]
ConflictResolutionChoice = Literal["keep_old", "replace", "mark_exception"]
ConflictDetectionStatus = Literal["pending", "processing", "completed", "failed"]
DecisionStatus = Literal["active", "superseded", "excepted", "rejected"]


class DecisionPairClassification(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    earlier_decision_id: str
    classification: ConflictClassification
    reason: str = Field(min_length=1, max_length=300)

    @field_validator("reason")
    @classmethod
    def require_one_sentence(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Reason cannot be blank")
        if len(re.findall(r"[.!?](?:\s|$)", normalized)) > 1:
            raise ValueError("Reason must be one sentence")
        return normalized


class ConflictClassificationOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    classifications: list[DecisionPairClassification]


class ConflictFindingResponse(BaseModel):
    id: str
    new_decision_id: str
    earlier_decision_id: str
    new_decision_text: str
    earlier_decision_text: str
    classification: ConflictClassification
    reason: str
    similarity: float
    retrieval_method: Literal["embedding", "token_overlap"]
    new_source_quote: str
    earlier_source_quote: str
    new_meeting_date: date | None
    earlier_meeting_date: date | None
    new_speaker_name: str | None
    earlier_speaker_name: str | None
    resolution_status: Literal["unresolved", "resolved"]
    resolution_choice: ConflictResolutionChoice | None = None
    hidden: bool
    created_at: datetime


class MeetingConflictsResponse(BaseModel):
    meeting_id: str
    detection_status: ConflictDetectionStatus
    error_code: Literal["rate_limited"] | None = None
    unresolved_count: int
    findings: list[ConflictFindingResponse]


class ConflictResolutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    choice: ConflictResolutionChoice
    change: bool = False
    note: str | None = Field(default=None, max_length=500)

    @field_validator("note")
    @classmethod
    def normalize_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None


class ConflictResolutionAudit(BaseModel):
    id: int
    finding_id: str
    choice: ConflictResolutionChoice
    previous_new_status: DecisionStatus
    previous_earlier_status: DecisionStatus
    new_new_status: DecisionStatus
    new_earlier_status: DecisionStatus
    resolved_at: datetime
    note: str | None


class DecisionHistoryResponse(BaseModel):
    decision_id: str
    text: str
    status: DecisionStatus
    related_decision_id: str | None
    superseded_by_decision_id: str | None
    findings: list[ConflictFindingResponse]
    audit: list[ConflictResolutionAudit]
