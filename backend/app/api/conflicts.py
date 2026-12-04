import logging
import sqlite3
from sqlite3 import Connection
from typing import Iterator

from fastapi import APIRouter, Depends, HTTPException, Request

from app.security import rate_limit
from app.services.audit_service import record_request_audit
from app.services.auth_service import require_user
from app.services.workspace_service import ActiveWorkspace, require_workspace

from app.schemas.conflicts import (
    ConflictFindingResponse,
    ConflictResolutionRequest,
    DecisionHistoryResponse,
    MeetingConflictsResponse,
)
from app.services.decision_conflict_service import (
    ConflictResolutionError,
    GroqDecisionConflictService,
    decision_history,
    list_meeting_conflicts,
    resolve_conflict,
    run_conflict_detection,
)
from app.services.groq_service import (
    GroqAnalysisService,
    GroqConfigurationError,
    GroqProviderError,
)

logger = logging.getLogger(__name__)
router = APIRouter(tags=["decision conflicts"], dependencies=[Depends(require_user)])


def get_connection(request: Request) -> Iterator[Connection]:
    connection = request.app.state.database.connect()
    try:
        yield connection
    finally:
        connection.close()


def classifier_factory(request: Request):
    injected = request.app.state.conflict_classifier_factory
    if injected is not None:
        return injected
    service = request.app.state.analysis_service
    if service is None:
        try:
            service = GroqAnalysisService.from_environment()
        except GroqConfigurationError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        request.app.state.analysis_service = service
    return lambda: GroqDecisionConflictService.from_analysis_service(service)


def mark_detection_status(
    connection: Connection,
    meeting_id: str,
    detection_status: str,
    error_code: str | None = None,
) -> None:
    connection.execute(
        "UPDATE meetings SET conflict_detection_status = ?, "
        "conflict_detection_error_code = ? WHERE id = ?",
        (detection_status, error_code, meeting_id),
    )
    connection.commit()


@router.get(
    "/meetings/{meeting_id}/conflicts",
    response_model=MeetingConflictsResponse,
)
def get_meeting_conflicts(
    meeting_id: str,
    include_hidden: bool = False,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> MeetingConflictsResponse:
    result = list_meeting_conflicts(
        connection, meeting_id, include_hidden, workspace_id=workspace.id
    )
    if result is None:
        raise HTTPException(status_code=404, detail="Meeting not found")
    return result


@router.post(
    "/meetings/{meeting_id}/conflicts/retry",
    response_model=MeetingConflictsResponse,
    dependencies=[Depends(rate_limit("conflict_retry"))],
)
def retry_meeting_conflicts(
    meeting_id: str,
    request: Request,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> MeetingConflictsResponse:
    meeting = connection.execute(
        "SELECT analysis_status FROM meetings WHERE id = ? AND workspace_id = ?",
        (meeting_id, workspace.id),
    ).fetchone()
    if meeting is None:
        raise HTTPException(status_code=404, detail="Meeting not found")
    if meeting["analysis_status"] != "completed":
        raise HTTPException(
            status_code=409,
            detail="Conflict detection can only run after a completed analysis.",
        )
    factory = classifier_factory(request)
    mark_detection_status(connection, meeting_id, "processing")
    try:
        run_conflict_detection(
            connection,
            meeting_id,
            factory,
            request.app.state.decision_embedder,
        )
    except Exception as error:
        logger.exception("Conflict detection retry failed for meeting_id=%s", meeting_id)
        error_code = error.code if isinstance(error, GroqProviderError) else None
        mark_detection_status(connection, meeting_id, "failed", error_code)
        raise HTTPException(
            status_code=502,
            detail=(
                {
                    "code": error_code,
                    "message": "Conflict detection failed; the saved analysis is unchanged. You can retry.",
                }
                if error_code
                else "Conflict detection failed; the saved analysis is unchanged. You can retry."
            ),
        ) from error
    mark_detection_status(connection, meeting_id, "completed")
    result = list_meeting_conflicts(connection, meeting_id, workspace_id=workspace.id)
    if result is None:
        raise HTTPException(status_code=404, detail="Meeting not found")
    return result


@router.get(
    "/decisions/{decision_id}/history",
    response_model=DecisionHistoryResponse,
)
def get_decision_history(
    decision_id: str,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> DecisionHistoryResponse:
    result = decision_history(connection, decision_id, workspace_id=workspace.id)
    if result is None:
        raise HTTPException(status_code=404, detail="Decision not found")
    return result


@router.post(
    "/conflicts/{finding_id}/resolve",
    response_model=ConflictFindingResponse,
)
def resolve_meeting_conflict(
    finding_id: str,
    resolution: ConflictResolutionRequest,
    request: Request,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> ConflictFindingResponse:
    try:
        result = resolve_conflict(
            connection, finding_id, resolution, workspace_id=workspace.id
        )
        record_request_audit(
            connection,
            request,
            action="conflict.resolved",
            target_type="conflict_finding",
            target_id=finding_id,
            workspace_id=workspace.id,
            details={"choice": resolution.choice, "change": resolution.change},
            commit=True,
        )
        return result
    except KeyError as error:
        raise HTTPException(status_code=404, detail="Conflict finding not found") from error
    except ConflictResolutionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except sqlite3.Error as error:
        logger.exception("Database error resolving conflict finding_id=%s", finding_id)
        raise HTTPException(
            status_code=500,
            detail="Database error while resolving conflict.",
        ) from error
