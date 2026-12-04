from datetime import date, datetime, timedelta, timezone
from sqlite3 import Connection, Row
from typing import Iterator

from fastapi import APIRouter, Depends, HTTPException, Request

from app.schemas.tasks import ProposedTaskUpdate, TaskResponse, TaskStatusUpdate
from app.security import rate_limit
from app.services.audit_service import record_request_audit
from app.services.auth_service import require_user
from app.services.workspace_service import ActiveWorkspace, require_workspace
from app.services.deadline_service import resolve_relative_deadline
from app.services.people_service import get_person, resolve_person_mapping
from app.services.reminder_service import workspace_timezone
from app.services.trello_service import (
    TrelloConfigurationError,
    TrelloSyncError,
    TrelloTaskSyncService,
)
from app.services.reminder_service import schedule_task_reminders

router = APIRouter(tags=["tasks"], dependencies=[Depends(require_user)])
UNDO_WINDOW = timedelta(seconds=10)


def get_connection(request: Request) -> Iterator[Connection]:
    connection = request.app.state.database.connect()
    try:
        yield connection
    finally:
        connection.close()


def row_to_task(row: Row, connection: Connection | None = None) -> TaskResponse:
    owner_person_id = row["owner_person_id"] if "owner_person_id" in row.keys() else None
    speaker_person_id = row["speaker_person_id"] if "speaker_person_id" in row.keys() else None

    row_keys = row.keys()
    row_workspace_id = row["workspace_id"] if "workspace_id" in row_keys else None

    if owner_person_id:
        owner_roster_status = "mapped"
    elif row["owner"]:
        if connection is not None:
            _, owner_roster_status = resolve_person_mapping(
                connection, row["owner"], workspace_id=row_workspace_id
            )
        else:
            owner_roster_status = "unmapped"
    else:
        owner_roster_status = None

    if speaker_person_id:
        speaker_roster_status = "mapped"
    elif row["speaker_name"]:
        if connection is not None:
            _, speaker_roster_status = resolve_person_mapping(
                connection, row["speaker_name"], workspace_id=row_workspace_id
            )
        else:
            speaker_roster_status = "unmapped"
    else:
        speaker_roster_status = None

    return TaskResponse(
        id=row["id"],
        meeting_id=row["meeting_id"],
        meeting_title=row["meeting_title"],
        meeting_date=date.fromisoformat(row["meeting_date"])
        if row["meeting_date"]
        else None,
        description=row["description"],
        speaker_name=row["speaker_name"],
        speaker_attribution_status=row["speaker_attribution_status"],
        speaker_person_id=speaker_person_id,
        speaker_roster_status=speaker_roster_status,
        owner=row["owner"],
        owner_person_id=owner_person_id,
        owner_roster_status=owner_roster_status,
        due_date=date.fromisoformat(row["due_date"]) if row["due_date"] else None,
        due_date_text=row["due_date_text"],
        deadline_text=row["deadline_text"] if "deadline_text" in row.keys() else row["due_date_text"],
        deadline_certainty=row["deadline_certainty"] if "deadline_certainty" in row.keys() else "none",
        source_decision_id=row["source_decision_id"] if "source_decision_id" in row.keys() else None,
        has_unresolved_conflict=bool(row["has_unresolved_conflict"])
        if "has_unresolved_conflict" in row.keys()
        else False,
        evidence_text=row["evidence_text"],
        confidence=row["confidence"],
        approval_status=row["approval_status"],
        task_status=row["task_status"],
        external_provider=row["external_provider"],
        external_task_id=row["external_task_id"],
        external_task_url=row["external_task_url"]
        if "external_task_url" in row.keys()
        else None,
        external_sync_status=row["external_sync_status"],
        external_sync_error=row["external_sync_error"],
        external_synced_at=datetime.fromisoformat(row["external_synced_at"])
        if row["external_synced_at"]
        else None,
        external_sync_attempt_at=datetime.fromisoformat(row["external_sync_attempt_at"])
        if row["external_sync_attempt_at"]
        else None,
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def task_query(connection: Connection, condition: str, values: tuple) -> list[TaskResponse]:
    rows = connection.execute(
        f"""
        SELECT t.*, m.title AS meeting_title, m.meeting_date, m.workspace_id,
               EXISTS (
                   SELECT 1 FROM conflict_findings f
                   WHERE f.resolution_status = 'unresolved'
                     AND f.classification IN ('contradicts', 'supersedes')
                     AND (
                         f.new_decision_id = t.source_decision_id
                         OR f.earlier_decision_id = t.source_decision_id
                     )
               ) AS has_unresolved_conflict
        FROM tasks t
        JOIN meetings m ON m.id = t.meeting_id
        WHERE {condition}
        ORDER BY t.created_at DESC, t.source_item_key
        """,
        values,
    ).fetchall()
    return [row_to_task(row, connection) for row in rows]


def get_task_row(
    connection: Connection,
    meeting_id: str,
    task_id: str,
    workspace_id: str | None = None,
) -> Row:
    ws_filter = " AND m.workspace_id = ?" if workspace_id is not None else ""
    params: tuple = (
        (task_id, meeting_id, workspace_id)
        if workspace_id is not None
        else (task_id, meeting_id)
    )
    row = connection.execute(
        f"""
        SELECT t.*, m.title AS meeting_title, m.meeting_date, m.workspace_id,
               EXISTS (
                   SELECT 1 FROM conflict_findings f
                   WHERE f.resolution_status = 'unresolved'
                     AND f.classification IN ('contradicts', 'supersedes')
                     AND (
                         f.new_decision_id = t.source_decision_id
                         OR f.earlier_decision_id = t.source_decision_id
                     )
               ) AS has_unresolved_conflict
        FROM tasks t
        JOIN meetings m ON m.id = t.meeting_id
        WHERE t.id = ? AND t.meeting_id = ?{ws_filter}
        """,
        params,
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return row


def require_proposed(row: Row) -> None:
    if row["approval_status"] != "proposed":
        raise HTTPException(
            status_code=409,
            detail="Only proposed tasks can be changed through meeting review.",
        )


@router.get("/meetings/{meeting_id}/tasks", response_model=list[TaskResponse])
def list_meeting_tasks(
    meeting_id: str,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> list[TaskResponse]:
    meeting = connection.execute(
        "SELECT id FROM meetings WHERE id = ? AND workspace_id = ?",
        (meeting_id, workspace.id),
    ).fetchone()
    if meeting is None:
        raise HTTPException(status_code=404, detail="Meeting not found")
    return task_query(
        connection,
        "t.meeting_id = ? AND m.workspace_id = ? AND t.approval_status != 'removed'",
        (meeting_id, workspace.id),
    )


@router.patch(
    "/meetings/{meeting_id}/tasks/{task_id}",
    response_model=TaskResponse,
)
def edit_proposed_task(
    meeting_id: str,
    task_id: str,
    update: ProposedTaskUpdate,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> TaskResponse:
    row = get_task_row(connection, meeting_id, task_id, workspace_id=workspace.id)
    require_proposed(row)
    field_map = {
        "description": ("description", lambda value: value),
        "due_date": ("due_date", lambda value: value.isoformat() if value else None),
        "due_date_text": ("due_date_text", lambda value: value),
        "deadline_text": ("deadline_text", lambda value: value),
    }
    assignments: list[str] = []
    values: list[str | None] = []
    for field in update.model_fields_set:
        if field in field_map:
            column, normalize = field_map[field]
            assignments.append(f"{column} = ?")
            values.append(normalize(getattr(update, field)))

    if "owner" in update.model_fields_set or "owner_person_id" in update.model_fields_set:
        owner_name = update.owner if "owner" in update.model_fields_set else row["owner"]
        if "owner_person_id" in update.model_fields_set and update.owner_person_id:
            person = get_person(
                connection, update.owner_person_id, workspace_id=workspace.id
            )
            if person:
                owner_name = person.display_name
                owner_person_id = person.id
            else:
                owner_person_id = None
        else:
            owner_person_id, _ = resolve_person_mapping(
                connection, owner_name, workspace_id=workspace.id
            )
        assignments.extend(["owner = ?", "owner_person_id = ?"])
        values.extend([owner_name, owner_person_id])

    # User-confirmed edits make the result explicit. Relative phrase edits are
    # resolved again from the meeting date and workspace timezone.
    if "due_date" in update.model_fields_set or "due_date_text" in update.model_fields_set or "deadline_text" in update.model_fields_set:
        if "deadline_text" in update.model_fields_set:
            phrase = update.deadline_text
        elif "due_date_text" in update.model_fields_set:
            phrase = update.due_date_text
        else:
            phrase = row["deadline_text"] or row["due_date_text"]

        if "due_date" in update.model_fields_set and update.due_date is not None:
            resolved_date = update.due_date
            certainty = "explicit"
        elif "due_date" in update.model_fields_set and update.due_date is None:
            resolved_date = None
            if phrase:
                meeting_date = date.fromisoformat(row["meeting_date"]) if row["meeting_date"] else None
                resolved_date, certainty = resolve_relative_deadline(
                    phrase,
                    meeting_date,
                    workspace_timezone(),
                )
            else:
                certainty = "none"
        else:
            resolved_date = row["due_date"]
            if resolved_date:
                resolved_date = date.fromisoformat(resolved_date)
            if resolved_date is not None:
                certainty = "explicit"
            elif phrase:
                meeting_date = date.fromisoformat(row["meeting_date"]) if row["meeting_date"] else None
                resolved_date, certainty = resolve_relative_deadline(
                    phrase,
                    meeting_date,
                    workspace_timezone(),
                )
            else:
                certainty = "none"

        assignments.extend(["due_date = ?", "due_date_text = ?", "deadline_text = ?", "deadline_certainty = ?"])
        values.extend([
            resolved_date.isoformat() if resolved_date else None,
            phrase,
            phrase,
            certainty,
        ])
    now = datetime.now(timezone.utc).isoformat()
    assignments.append("updated_at = ?")
    values.extend([now, task_id, meeting_id])
    cursor = connection.execute(
        f"""
        UPDATE tasks SET {', '.join(assignments)}
        WHERE id = ? AND meeting_id = ? AND approval_status = 'proposed'
        """,
        values,
    )
    if cursor.rowcount != 1:
        raise HTTPException(status_code=409, detail="Only proposed tasks can be edited")
    connection.commit()
    return row_to_task(get_task_row(connection, meeting_id, task_id))


@router.post(
    "/meetings/{meeting_id}/tasks/{task_id}/approve",
    response_model=TaskResponse,
)
def approve_task(
    meeting_id: str,
    task_id: str,
    request: Request,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> TaskResponse:
    get_task_row(connection, meeting_id, task_id, workspace_id=workspace.id)
    now = datetime.now(timezone.utc).isoformat()
    proposed = connection.execute(
        "SELECT deadline_certainty, due_date FROM tasks "
        "WHERE id = ? AND meeting_id = ?",
        (task_id, meeting_id),
    ).fetchone()
    if proposed and proposed["deadline_certainty"] == "ambiguous" and not proposed["due_date"]:
        raise HTTPException(
            status_code=409,
            detail="Confirm or enter a calendar date before approving this task.",
        )
    cursor = connection.execute(
        """
        UPDATE tasks
        SET approval_status = 'approved', task_status = 'pending',
            approved_at = ?, removed_at = NULL, updated_at = ?
        WHERE id = ? AND meeting_id = ? AND approval_status = 'proposed'
        """,
        (now, now, task_id, meeting_id),
    )
    if cursor.rowcount != 1:
        row = connection.execute(
            "SELECT approval_status FROM tasks WHERE id = ? AND meeting_id = ?",
            (task_id, meeting_id),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Task not found")
        if row["approval_status"] == "approved":
            approved_row = get_task_row(connection, meeting_id, task_id)
            if approved_row["due_date"]:
                schedule_task_reminders(
                    connection,
                    task_id,
                    date.fromisoformat(approved_row["due_date"]),
                )
                connection.commit()
            return row_to_task(approved_row)
        raise HTTPException(status_code=409, detail="Only proposed tasks can be approved")
    record_request_audit(
        connection,
        request,
        action="task.approved",
        target_type="task",
        target_id=task_id,
        details={"meeting_id": meeting_id},
    )
    connection.commit()
    approved_row = get_task_row(connection, meeting_id, task_id)
    if approved_row["due_date"]:
        schedule_task_reminders(
            connection,
            task_id,
            date.fromisoformat(approved_row["due_date"]),
        )
        connection.commit()
    return row_to_task(approved_row)


@router.post(
    "/tasks/{task_id}/sync-trello",
    response_model=TaskResponse,
    dependencies=[Depends(rate_limit("trello_sync"))],
)
def sync_task_to_trello(
    task_id: str,
    request: Request,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> TaskResponse:
    row = connection.execute(
        """
        SELECT t.*, m.title AS meeting_title, m.meeting_date
        FROM tasks t
        JOIN meetings m ON m.id = t.meeting_id
        WHERE t.id = ? AND m.workspace_id = ?
        """,
        (task_id, workspace.id),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Task not found")
    if row["approval_status"] != "approved":
        raise HTTPException(
            status_code=409,
            detail="Only approved tasks can be synced to Trello.",
        )
    if row["external_sync_status"] == "synced" and row["external_task_id"]:
        return row_to_task(row)
    if row["external_sync_status"] == "syncing":
        raise HTTPException(
            status_code=409,
            detail="A Trello sync is already in progress for this task.",
        )

    now = datetime.now(timezone.utc).isoformat()
    connection.execute(
        """
        UPDATE tasks
        SET external_provider = 'trello',
            external_sync_status = 'syncing',
            external_sync_error = NULL,
            external_sync_attempt_at = ?,
            updated_at = ?
        WHERE id = ?
        """,
        (now, now, task_id),
    )
    connection.commit()

    service = getattr(request.app.state, "trello_service", None)
    if service is None:
        config = connection.execute(
            "SELECT list_id FROM trello_config WHERE workspace_id = ?",
            (workspace.id,),
        ).fetchone()
        if config is None:
            raise HTTPException(
                status_code=409,
                detail="Configure a Trello workspace, board, and destination list first.",
            )
        try:
            service = TrelloTaskSyncService.from_environment(
                list_id=config["list_id"]
            )
        except TrelloConfigurationError as error:
            connection.execute(
                """
                UPDATE tasks
                SET external_sync_status = 'failed',
                    external_sync_error = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (str(error), datetime.now(timezone.utc).isoformat(), task_id),
            )
            connection.commit()
            raise HTTPException(status_code=503, detail=str(error)) from error

    # Look up roster trello_member_id for this task's owner person.
    # Pass "" (empty string, not None) when owner exists but has no member ID,
    # so create_card() knows NOT to fall back to the legacy env map.
    roster_trello_member_id = None
    if row["owner_person_id"]:
        person_row = connection.execute(
            "SELECT trello_member_id, active FROM people WHERE id = ?",
            (row["owner_person_id"],),
        ).fetchone()
        if person_row and person_row["active"]:
            # Set to member_id string if present, or "" to suppress legacy fallback.
            roster_trello_member_id = person_row["trello_member_id"] or ""

    task_payload = {
        "description": row["description"],
        "owner": row["owner"],
        "due_date": row["due_date"],
        "due_date_text": row["due_date_text"],
        "deadline_text": row["deadline_text"] if "deadline_text" in row.keys() else row["due_date_text"],
        "evidence_text": row["evidence_text"],
        "meeting_id": row["meeting_id"],
        "meeting_title": row["meeting_title"],
        "roster_trello_member_id": roster_trello_member_id,
    }
    try:
        external_task_id, external_task_url = service.create_card(task_payload)
    except TrelloSyncError as error:
        connection.execute(
            """
            UPDATE tasks
            SET external_sync_status = 'failed',
                external_sync_error = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (str(error), datetime.now(timezone.utc).isoformat(), task_id),
        )
        record_request_audit(
            connection,
            request,
            action="trello.sync_failed",
            target_type="task",
            target_id=task_id,
            details={"error": str(error)},
        )
        connection.commit()
        raise HTTPException(status_code=502, detail=str(error)) from error

    synced_at = datetime.now(timezone.utc).isoformat()
    connection.execute(
        """
        UPDATE tasks
        SET external_provider = 'trello',
            external_task_id = ?,
            external_task_url = ?,
            external_sync_status = 'synced',
            external_sync_error = NULL,
            external_synced_at = ?,
            updated_at = ?
        WHERE id = ?
        """,
        (external_task_id, external_task_url, synced_at, synced_at, task_id),
    )
    record_request_audit(
        connection,
        request,
        action="trello.synced",
        target_type="task",
        target_id=task_id,
        details={"external_task_id": external_task_id},
    )
    connection.commit()
    return row_to_task(get_task_row(connection, row["meeting_id"], task_id))


@router.post(
    "/meetings/{meeting_id}/tasks/{task_id}/reject",
    response_model=TaskResponse,
)
def reject_task(
    meeting_id: str,
    task_id: str,
    request: Request,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> TaskResponse:
    get_task_row(connection, meeting_id, task_id, workspace_id=workspace.id)
    now = datetime.now(timezone.utc).isoformat()
    cursor = connection.execute(
        """
        UPDATE tasks SET approval_status = 'rejected', updated_at = ?
        WHERE id = ? AND meeting_id = ? AND approval_status = 'proposed'
        """,
        (now, task_id, meeting_id),
    )
    if cursor.rowcount != 1:
        row = connection.execute(
            "SELECT approval_status FROM tasks WHERE id = ? AND meeting_id = ?",
            (task_id, meeting_id),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Task not found")
        if row["approval_status"] == "rejected":
            return row_to_task(get_task_row(connection, meeting_id, task_id))
        raise HTTPException(status_code=409, detail="Only proposed tasks can be rejected")
    record_request_audit(
        connection,
        request,
        action="task.rejected",
        target_type="task",
        target_id=task_id,
        details={"meeting_id": meeting_id},
    )
    connection.commit()
    return row_to_task(get_task_row(connection, meeting_id, task_id))


@router.delete(
    "/meetings/{meeting_id}/tasks/{task_id}",
    response_model=TaskResponse,
)
def remove_proposed_task(
    meeting_id: str,
    task_id: str,
    request: Request,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> TaskResponse:
    row = get_task_row(connection, meeting_id, task_id, workspace_id=workspace.id)
    if row["approval_status"] == "removed":
        return row_to_task(row)
    require_proposed(row)
    now = datetime.now(timezone.utc).isoformat()
    cursor = connection.execute(
        """
        UPDATE tasks
        SET approval_status = 'removed', removed_at = ?, updated_at = ?
        WHERE id = ? AND meeting_id = ? AND approval_status = 'proposed'
        """,
        (now, now, task_id, meeting_id),
    )
    if cursor.rowcount != 1:
        raise HTTPException(status_code=409, detail="Only proposed tasks can be removed")
    record_request_audit(
        connection,
        request,
        action="task.removed",
        target_type="task",
        target_id=task_id,
        details={"meeting_id": meeting_id},
    )
    connection.commit()
    return row_to_task(get_task_row(connection, meeting_id, task_id))


@router.post(
    "/meetings/{meeting_id}/tasks/{task_id}/undo",
    response_model=TaskResponse,
)
def undo_task_review(
    meeting_id: str,
    task_id: str,
    request: Request,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> TaskResponse:
    row = get_task_row(connection, meeting_id, task_id, workspace_id=workspace.id)
    timestamp = (
        row["approved_at"]
        if row["approval_status"] == "approved"
        else row["removed_at"]
        if row["approval_status"] == "removed"
        else None
    )
    if timestamp is None:
        if row["approval_status"] == "proposed":
            return row_to_task(row)
        raise HTTPException(status_code=409, detail="This task review action cannot be undone")
    if datetime.now(timezone.utc) - datetime.fromisoformat(timestamp) > UNDO_WINDOW:
        raise HTTPException(status_code=409, detail="The undo period has expired")
    now = datetime.now(timezone.utc).isoformat()
    connection.execute(
        """
        UPDATE tasks
        SET approval_status = 'proposed', task_status = 'pending',
            approved_at = NULL, removed_at = NULL, updated_at = ?
        WHERE id = ? AND meeting_id = ?
        """,
        (now, task_id, meeting_id),
    )
    connection.execute(
        """
        UPDATE reminders
        SET status = 'dismissed',
            dismissed_at = ?,
            updated_at = ?
        WHERE task_id = ? AND status IN ('pending', 'delivered')
        """,
        (now, now, task_id),
    )
    record_request_audit(
        connection,
        request,
        action="task.undo",
        target_type="task",
        target_id=task_id,
        details={"meeting_id": meeting_id},
    )
    connection.commit()
    return row_to_task(get_task_row(connection, meeting_id, task_id))


@router.get("/tasks", response_model=list[TaskResponse])
def list_approved_tasks(
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> list[TaskResponse]:
    return task_query(
        connection,
        "t.approval_status = 'approved' AND m.workspace_id = ?",
        (workspace.id,),
    )


@router.patch("/tasks/{task_id}", response_model=TaskResponse)
def update_task_status(
    task_id: str,
    update: TaskStatusUpdate,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> TaskResponse:
    row = connection.execute(
        """
        SELECT t.approval_status
        FROM tasks t
        JOIN meetings m ON m.id = t.meeting_id
        WHERE t.id = ? AND m.workspace_id = ?
        """,
        (task_id, workspace.id),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Task not found")
    if row["approval_status"] != "approved":
        raise HTTPException(status_code=409, detail="Only approved tasks have a task status")
    now = datetime.now(timezone.utc).isoformat()
    connection.execute(
        "UPDATE tasks SET task_status = ?, updated_at = ? WHERE id = ?",
        (update.task_status, now, task_id),
    )
    if update.task_status == "completed":
        connection.execute(
            """
            UPDATE reminders
            SET status = 'dismissed',
                dismissed_at = ?,
                updated_at = ?
            WHERE task_id = ? AND status IN ('pending', 'delivered')
            """,
            (now, now, task_id),
        )
    connection.commit()
    row = connection.execute(
        """
        SELECT t.*, m.title AS meeting_title, m.meeting_date
        FROM tasks t JOIN meetings m ON m.id = t.meeting_id
        WHERE t.id = ?
        """,
        (task_id,),
    ).fetchone()
    return row_to_task(row)
