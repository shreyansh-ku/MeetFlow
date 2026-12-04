from datetime import date
from typing import Literal

from pydantic import BaseModel


class RelatedDecision(BaseModel):
    id: str
    text: str
    topic: str | None
    project_id: str | None
    status: Literal["active", "superseded", "excepted", "rejected"]
    similarity_score: float
    method: Literal["embedding", "token_overlap"]
    source_quote: str
    meeting_date: date | None


class RelatedDecisionsResponse(BaseModel):
    decision_id: str
    text: str
    project_id: str | None
    source_quote: str
    meeting_date: date | None
    related: list[RelatedDecision]
