import logging
import sqlite3
from datetime import date, datetime, timezone
from json import loads
from sqlite3 import Connection, Row
from typing import Iterator
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.schemas.analysis import MeetingAnalysis
from app.schemas.comparison import (
    MeetingComparisonsResponse,
    ComparisonReviewDecision,
)
from app.schemas.meeting import (
    MeetingCreate,
    MeetingListItem,
    MeetingProjectUpdate,
    MeetingResponse,
)
from app.services.comparison_service import (
    GroqComparisonService,
    build_current_items,
    compare_and_store,
    load_comparisons,
    retrieve_prior_items,
    retrieve_relevant_candidates,
)
from app.services.groq_service import (
    GroqAnalysisService,
    GroqConfigurationError,
    GroqProviderError,
    OutputValidationError,
)
from app.security import MAX_TRANSCRIPT_BYTES, rate_limit
from app.services.auth_service import require_user
from app.services.workspace_service import ActiveWorkspace, require_workspace
from app.services.task_service import insert_proposed_tasks
from app.services.decision_memory_service import index_analysis_decisions
from app.services.decision_conflict_service import (
    GroqDecisionConflictService,
    run_conflict_detection,
)

logger = logging.getLogger(__name__)
router = APIRouter(tags=["meetings"], dependencies=[Depends(require_user)])


def get_connection(request: Request) -> Iterator[Connection]:
    connection = request.app.state.database.connect()
    try:
        yield connection
    finally:
        connection.close()


def get_analysis_service(request: Request) -> GroqAnalysisService:
    service = request.app.state.analysis_service
    if service is None:
        try:
            service = GroqAnalysisService.from_environment()
        except GroqConfigurationError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        request.app.state.analysis_service = service
    return service


def get_comparison_service(request: Request) -> GroqComparisonService:
    service = request.app.state.comparison_service
    if service is None:
        service = GroqComparisonService.from_analysis_service(
            get_analysis_service(request)
        )
        request.app.state.comparison_service = service
    return service


def row_to_meeting(row: Row) -> MeetingResponse:
    return MeetingResponse(
        id=row["id"],
        title=row["title"],
        meeting_date=date.fromisoformat(row["meeting_date"])
        if row["meeting_date"]
        else None,
        project_id=row["project_id"],
        transcript=row["transcript"],
        analysis_status=row["analysis_status"],
        comparison_status=row["comparison_status"],
        analysis=MeetingAnalysis.model_validate(loads(row["analysis_json"]))
        if row["analysis_json"]
        else None,
        created_at=datetime.fromisoformat(row["created_at"]),
    )


@router.post(
    "/meetings",
    response_model=MeetingResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_meeting(
    meeting: MeetingCreate,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> MeetingResponse:
    if len(meeting.transcript.encode("utf-8")) > MAX_TRANSCRIPT_BYTES:
        raise HTTPException(
            status_code=413,
            detail="Transcript exceeds the 200 KB maximum size.",
        )
    meeting_id = str(uuid4())
    created_at = datetime.now(timezone.utc)
    connection.execute(
        """
        INSERT INTO meetings (id, workspace_id, title, meeting_date, project_id, transcript, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            meeting_id,
            workspace.id,
            meeting.title,
            meeting.meeting_date.isoformat() if meeting.meeting_date else None,
            meeting.project_id,
            meeting.transcript,
            created_at.isoformat(),
        ),
    )
    connection.commit()
    return MeetingResponse(
        id=meeting_id,
        title=meeting.title,
        meeting_date=meeting.meeting_date,
        project_id=meeting.project_id,
        transcript=meeting.transcript,
        analysis_status="not_started",
        comparison_status="not_started",
        analysis=None,
        created_at=created_at,
    )


@router.get("/meetings", response_model=list[MeetingListItem])
def list_meetings(
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> list[MeetingListItem]:
    rows = connection.execute(
        """
        SELECT m.id, m.title, m.meeting_date, m.project_id, m.analysis_status,
               m.comparison_status, m.created_at,
               (SELECT COUNT(*) FROM tasks t
                WHERE t.meeting_id = m.id AND t.approval_status = 'proposed')
                   AS proposed_task_count,
               (SELECT COUNT(*) FROM tasks t
                WHERE t.meeting_id = m.id AND t.approval_status = 'approved')
                   AS approved_task_count,
               (SELECT COUNT(*) FROM comparisons c
                JOIN meetings em ON em.id = c.earlier_meeting_id
                WHERE c.current_meeting_id = m.id
                  AND (m.project_id IS NULL OR em.project_id IS NULL OR m.project_id = em.project_id))
                   AS possible_change_count
        FROM meetings m
        WHERE m.workspace_id = ?
        ORDER BY m.created_at DESC, m.id DESC
        """,
        (workspace.id,),
    ).fetchall()
    return [
        MeetingListItem(
            id=row["id"],
            title=row["title"],
            meeting_date=date.fromisoformat(row["meeting_date"])
            if row["meeting_date"]
            else None,
            project_id=row["project_id"],
            analysis_status=row["analysis_status"],
            comparison_status=row["comparison_status"],
            created_at=datetime.fromisoformat(row["created_at"]),
            proposed_task_count=row["proposed_task_count"],
            approved_task_count=row["approved_task_count"],
            possible_change_count=row["possible_change_count"],
        )
        for row in rows
    ]


@router.get("/meetings/{meeting_id}", response_model=MeetingResponse)
def get_meeting(
    meeting_id: str,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> MeetingResponse:
    row = connection.execute(
        "SELECT * FROM meetings WHERE id = ? AND workspace_id = ?",
        (meeting_id, workspace.id),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Meeting not found")
    return row_to_meeting(row)


@router.patch("/meetings/{meeting_id}", response_model=MeetingResponse)
def update_meeting_project(
    meeting_id: str,
    update: MeetingProjectUpdate,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> MeetingResponse:
    row = connection.execute(
        "SELECT id FROM meetings WHERE id = ? AND workspace_id = ?",
        (meeting_id, workspace.id),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Meeting not found")
    connection.execute(
        "UPDATE meetings SET project_id = ? WHERE id = ?",
        (update.project_id, meeting_id),
    )
    connection.execute(
        "UPDATE decisions SET project_id = ? WHERE meeting_id = ?",
        (update.project_id, meeting_id),
    )
    connection.commit()
    updated = connection.execute(
        "SELECT * FROM meetings WHERE id = ?",
        (meeting_id,),
    ).fetchone()
    return row_to_meeting(updated)


@router.post(
    "/meetings/{meeting_id}/analyze",
    response_model=MeetingAnalysis,
    dependencies=[Depends(rate_limit("analyze"))],
)
def analyze_meeting(
    meeting_id: str,
    request: Request,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> MeetingAnalysis:
    row = connection.execute(
        "SELECT * FROM meetings WHERE id = ? AND workspace_id = ?",
        (meeting_id, workspace.id),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Meeting not found")
    if row["analysis_status"] == "completed" and row["analysis_json"]:
        return MeetingAnalysis.model_validate(loads(row["analysis_json"]))
    if row["analysis_status"] == "processing":
        raise HTTPException(status_code=409, detail="Meeting analysis is already running")

    service = get_analysis_service(request)
    connection.execute(
        """
        UPDATE meetings
        SET analysis_status = 'processing', analysis_json = NULL
        WHERE id = ?
        """,
        (meeting_id,),
    )
    connection.commit()

    try:
        analysis = service.analyze(
            transcript=row["transcript"],
            meeting_title=row["title"],
            meeting_date=date.fromisoformat(row["meeting_date"])
            if row["meeting_date"]
            else None,
        )
    except GroqProviderError as error:
        update_analysis_failure(connection, meeting_id)
        logger.warning("Groq provider failure for meeting_id=%s", meeting_id)
        raise HTTPException(
            status_code=502,
            detail=(
                {"code": error.code, "message": "Groq could not complete the analysis. The meeting is saved; retry analysis."}
                if error.code
                else "Groq could not complete the analysis. The meeting is saved; retry analysis."
            ),
        ) from error
    except OutputValidationError as error:
        update_analysis_failure(connection, meeting_id)
        logger.warning("Groq output validation failed for meeting_id=%s", meeting_id)
        raise HTTPException(
            status_code=502,
            detail="Could not read the model response. The meeting is saved; retry analysis.",
        ) from error

    connection.execute(
        """
        UPDATE meetings
        SET analysis_status = 'completed', analysis_json = ?,
            conflict_detection_status = 'pending',
            conflict_detection_error_code = NULL
        WHERE id = ?
        """,
        (analysis.model_dump_json(), meeting_id),
    )
    index_analysis_decisions(
        connection,
        meeting_id,
        analysis,
        request.app.state.decision_embedder,
    )
    insert_proposed_tasks(connection, meeting_id, analysis)
    connection.commit()

    connection.execute(
        "UPDATE meetings SET conflict_detection_status = 'processing', "
        "conflict_detection_error_code = NULL WHERE id = ?",
        (meeting_id,),
    )
    connection.commit()
    try:
        classifier_factory = request.app.state.conflict_classifier_factory
        if classifier_factory is None:
            classifier_factory = lambda: GroqDecisionConflictService.from_analysis_service(
                service
            )
        run_conflict_detection(
            connection,
            meeting_id,
            classifier_factory,
            request.app.state.decision_embedder,
        )
    except Exception as error:
        logger.exception("Conflict detection failed for meeting_id=%s", meeting_id)
        connection.execute(
            "UPDATE meetings SET conflict_detection_status = 'failed', "
            "conflict_detection_error_code = ? WHERE id = ?",
            (
                error.code if isinstance(error, GroqProviderError) else None,
                meeting_id,
            ),
        )
        connection.commit()
    else:
        connection.execute(
            "UPDATE meetings SET conflict_detection_status = 'completed', "
            "conflict_detection_error_code = NULL WHERE id = ?",
            (meeting_id,),
        )
        connection.commit()
    return analysis


def update_analysis_failure(connection: Connection, meeting_id: str) -> None:
    connection.execute(
        """
        UPDATE meetings
        SET analysis_status = 'failed', analysis_json = NULL
        WHERE id = ?
        """,
        (meeting_id,),
    )
    connection.commit()


@router.get(
    "/meetings/{meeting_id}/comparisons",
    response_model=MeetingComparisonsResponse,
)
def get_meeting_comparisons(
    meeting_id: str,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> MeetingComparisonsResponse:
    try:
        return load_comparisons(connection, meeting_id, workspace_id=workspace.id)
    except ValueError as error:
        raise HTTPException(status_code=404, detail="Meeting not found") from error


@router.post(
    "/meetings/{meeting_id}/compare",
    response_model=MeetingComparisonsResponse,
)
def compare_meeting(
    meeting_id: str,
    request: Request,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> MeetingComparisonsResponse:
    meeting = connection.execute(
        "SELECT analysis_status, analysis_json, comparison_status "
        "FROM meetings WHERE id = ? AND workspace_id = ?",
        (meeting_id, workspace.id),
    ).fetchone()
    if meeting is None:
        raise HTTPException(status_code=404, detail="Meeting not found")
    if meeting["analysis_status"] != "completed" or not meeting["analysis_json"]:
        raise HTTPException(status_code=409, detail="Analyze the meeting before comparing it")
    if meeting["comparison_status"] == "completed":
        return load_comparisons(connection, meeting_id, workspace_id=workspace.id)
    if meeting["comparison_status"] == "processing":
        raise HTTPException(status_code=409, detail="Meeting comparison is already running")

    analysis = MeetingAnalysis.model_validate(loads(meeting["analysis_json"]))
    current_row = connection.execute(
        "SELECT title, meeting_date FROM meetings WHERE id = ?",
        (meeting_id,),
    ).fetchone()
    current_items = build_current_items(
        meeting_id,
        current_row["title"],
        date.fromisoformat(current_row["meeting_date"])
        if current_row["meeting_date"]
        else None,
        analysis,
    )
    prior_items = retrieve_prior_items(connection, meeting_id)
    _, _, allowed_pairs = retrieve_relevant_candidates(current_items, prior_items)
    if not allowed_pairs:
        connection.execute(
            "UPDATE meetings SET comparison_status = 'completed' WHERE id = ?",
            (meeting_id,),
        )
        connection.commit()
        return load_comparisons(connection, meeting_id, workspace_id=workspace.id)

    service = get_comparison_service(request)
    connection.execute(
        "UPDATE meetings SET comparison_status = 'processing' WHERE id = ?",
        (meeting_id,),
    )
    connection.commit()

    try:
        result = compare_and_store(
            connection=connection,
            current_meeting_id=meeting_id,
            analysis=analysis,
            service=service,
        )
    except (GroqProviderError, OutputValidationError, sqlite3.Error) as error:
        connection.execute(
            "UPDATE meetings SET comparison_status = 'failed' WHERE id = ?",
            (meeting_id,),
        )
        connection.commit()
        if isinstance(error, GroqProviderError):
            logger.warning("Groq comparison provider failure for meeting_id=%s", meeting_id)
            raise HTTPException(
                status_code=502,
                detail=(
                    {"code": error.code, "message": "Earlier meetings could not be compared. Analysis is saved; retry comparison."}
                    if error.code
                    else "Earlier meetings could not be compared. Analysis is saved; retry comparison."
                ),
            ) from error
        if isinstance(error, OutputValidationError):
            logger.warning("Groq comparison validation failed for meeting_id=%s", meeting_id)
            raise HTTPException(
                status_code=502,
                detail="Could not validate the comparison. Analysis is saved; retry comparison.",
            ) from error
        logger.exception("Database failure while comparing meeting_id=%s", meeting_id)
        raise HTTPException(
            status_code=500,
            detail="Could not save the comparison. Analysis is saved; retry comparison.",
        ) from error
    return result


@router.post(
    "/meetings/{meeting_id}/comparisons/{comparison_id}/decision",
    response_model=MeetingComparisonsResponse,
)
def decide_comparison(
    meeting_id: str,
    comparison_id: str,
    decision: ComparisonReviewDecision,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> MeetingComparisonsResponse:
    comparison = connection.execute(
        """
        SELECT c.id FROM comparisons c
        JOIN meetings m ON m.id = c.current_meeting_id
        WHERE c.id = ? AND c.current_meeting_id = ? AND m.workspace_id = ?
        """,
        (comparison_id, meeting_id, workspace.id),
    ).fetchone()
    if comparison is None:
        raise HTTPException(status_code=404, detail="Comparison not found")
    connection.execute(
        "UPDATE comparisons SET review_decision = ? WHERE id = ?",
        (decision.decision, comparison_id),
    )
    connection.commit()
    return load_comparisons(connection, meeting_id, workspace_id=workspace.id)
