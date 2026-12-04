from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.analysis import MeetingAnalysis


class MeetingCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    meeting_date: date | None = None
    project_id: str | None = Field(default=None, max_length=200)
    transcript: str = Field(min_length=1)

    @field_validator("title")
    @classmethod
    def normalize_title(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Title cannot be empty")
        return normalized

    @field_validator("transcript")
    @classmethod
    def require_transcript_content(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Transcript cannot be empty")
        return normalized

    @field_validator("project_id")
    @classmethod
    def normalize_project_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None


class MeetingProjectUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str | None = Field(max_length=200)

    @field_validator("project_id")
    @classmethod
    def normalize_project_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None


class MeetingResponse(BaseModel):
    id: str
    title: str
    meeting_date: date | None
    project_id: str | None = None
    transcript: str
    analysis_status: str
    comparison_status: str = "not_started"
    analysis: MeetingAnalysis | None = None
    created_at: datetime


class MeetingListItem(BaseModel):
    id: str
    title: str
    meeting_date: date | None
    project_id: str | None = None
    analysis_status: str
    comparison_status: str = "not_started"
    created_at: datetime
    proposed_task_count: int = 0
    approved_task_count: int = 0
    possible_change_count: int = 0
