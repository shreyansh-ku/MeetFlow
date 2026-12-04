from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ApprovalStatus = Literal["proposed", "approved", "rejected", "removed"]
TaskStatus = Literal["pending", "in_progress", "completed"]
ExternalSyncStatus = Literal["never_synced", "syncing", "synced", "failed"]


class TaskResponse(BaseModel):
    id: str
    meeting_id: str
    meeting_title: str
    meeting_date: date | None
    description: str
    speaker_name: str | None
    speaker_attribution_status: Literal["identified", "unknown", "ambiguous"] = "unknown"
    speaker_person_id: str | None = None
    speaker_roster_status: Literal["mapped", "unmapped", "ambiguous", None] = None
    owner: str | None
    owner_person_id: str | None = None
    owner_roster_status: Literal["mapped", "unmapped", "ambiguous", None] = None
    roster_note: str | None = None
    due_date: date | None
    due_date_text: str | None
    deadline_text: str | None = None
    deadline_certainty: Literal["explicit", "resolved", "ambiguous", "none"] = "none"
    source_decision_id: str | None = None
    has_unresolved_conflict: bool = False
    evidence_text: str
    confidence: Literal["high", "medium", "low"]
    approval_status: ApprovalStatus
    task_status: TaskStatus
    external_provider: str | None = None
    external_task_id: str | None = None
    external_task_url: str | None = None
    external_sync_status: ExternalSyncStatus = "never_synced"
    external_sync_error: str | None = None
    external_synced_at: datetime | None = None
    external_sync_attempt_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ProposedTaskUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str | None = Field(default=None, min_length=1, max_length=1000)
    owner: str | None = Field(default=None, max_length=200)
    owner_person_id: str | None = None
    due_date: date | None = None
    due_date_text: str | None = Field(default=None, max_length=200)
    deadline_text: str | None = Field(default=None, max_length=200)

    @field_validator("description")
    @classmethod
    def normalize_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("Description cannot be empty")
        return normalized

    @field_validator("owner", "due_date_text")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None

    @model_validator(mode="after")
    def require_at_least_one_field(self) -> "ProposedTaskUpdate":
        if not self.model_fields_set:
            raise ValueError("Provide at least one task field to update")
        return self


class TaskStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_status: TaskStatus
