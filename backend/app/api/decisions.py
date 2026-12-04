from sqlite3 import Connection
from typing import Iterator, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.schemas.decision_log import DecisionLogResponse
from app.schemas.decisions import RelatedDecisionsResponse
from app.services.decision_memory_service import (
    DecisionEmbedder,
    retrieve_related_decisions,
)
from app.services.decision_log_service import list_decisions
from app.services.auth_service import require_user
from app.services.workspace_service import ActiveWorkspace, require_workspace

router = APIRouter(tags=["decisions"], dependencies=[Depends(require_user)])
DecisionStatus = Literal["active", "superseded", "excepted", "rejected"]


def get_connection(request: Request) -> Iterator[Connection]:
    connection = request.app.state.database.connect()
    try:
        yield connection
    finally:
        connection.close()


@router.get("/decisions", response_model=DecisionLogResponse)
def get_decisions(
    search: str | None = Query(default=None, max_length=200),
    project_id: str | None = Query(default=None, max_length=200),
    unscoped: bool = False,
    status: DecisionStatus | None = None,
    meeting_id: str | None = None,
    decision_id: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> DecisionLogResponse:
    if project_id is not None and unscoped:
        raise HTTPException(
            status_code=422,
            detail="Use either project_id or unscoped, not both.",
        )
    return list_decisions(
        connection,
        workspace_id=workspace.id,
        search=search,
        project_id=project_id,
        unscoped=unscoped,
        status=status,
        meeting_id=meeting_id,
        decision_id=decision_id,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/decisions/{decision_id}/related",
    response_model=RelatedDecisionsResponse,
)
def get_related_decisions(
    decision_id: str,
    request: Request,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> RelatedDecisionsResponse:
    embedder: DecisionEmbedder | None = request.app.state.decision_embedder
    result = retrieve_related_decisions(
        connection,
        decision_id,
        embedder=embedder,
        workspace_id=workspace.id,
    )
    if result is None:
        raise HTTPException(status_code=404, detail="Decision not found")
    return result
