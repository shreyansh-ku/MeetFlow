from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel

DecisionStatus = Literal["active", "superseded", "excepted", "rejected"]


class DecisionLogItem(BaseModel):
    id: str
    text: str
    topic: str | None
    project_id: str | None
    source_quote: str
    speaker_name: str | None
    speaker_person_id: str | None = None
    speaker_roster_status: Literal["mapped", "unmapped", "ambiguous", None] = None
    meeting_id: str
    meeting_title: str
    meeting_date: date | None
    status: DecisionStatus
    superseded_by_decision_id: str | None
    superseded_by_decision_text: str | None
    superseded_by_date: date | None
    created_at: datetime


class DecisionLogResponse(BaseModel):
    items: list[DecisionLogItem]
    total: int
    page: int
    page_size: int
    pages: int
