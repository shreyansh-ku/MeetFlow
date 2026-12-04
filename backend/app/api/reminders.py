from datetime import date, datetime, timezone
from sqlite3 import Connection
from typing import Iterator

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.services.audit_service import record_request_audit
from app.services.auth_service import require_user
from app.services.reminder_service import reconcile_reminders, workspace_timezone
from app.services.slack_service import SlackDeliveryService, process_pending_reminder_deliveries
from app.services.workspace_service import ActiveWorkspace, require_workspace

router = APIRouter(tags=["reminders"], dependencies=[Depends(require_user)])


def get_connection(request: Request) -> Iterator[Connection]:
    connection = request.app.state.database.connect()
    try:
        yield connection
    finally:
        connection.close()


def _get_slack_service(request: Request) -> SlackDeliveryService:
    return getattr(request.app.state, "slack_service", None) or SlackDeliveryService.from_environment()


class ReminderDismiss(BaseModel):
    reminder_ids: list[str]


@router.get("/reminders")
def list_reminders(
    request: Request,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> dict:
    slack_service = _get_slack_service(request)
    reconcile_reminders(
        request.app.state.database,
        slack_service=slack_service,
        workspace_id=workspace.id,
    )
    today = date.today().isoformat()
    rows = connection.execute(
        """
        SELECT r.id, r.task_id, t.meeting_id, r.reminder_type, r.scheduled_at, r.timezone,
               r.status, r.delivered_at, r.dismissed_at,
               t.description, t.owner, t.due_date, t.task_status,
               t.approval_status, m.title AS meeting_title,
               nd.status AS delivery_status, nd.channel AS delivery_channel,
               nd.attempts AS delivery_attempts, nd.last_error AS delivery_error,
               nd.sent_at AS delivery_sent_at
        FROM reminders r
        JOIN tasks t ON t.id = r.task_id
        JOIN meetings m ON m.id = t.meeting_id
        LEFT JOIN notification_deliveries nd ON nd.dedupe_key = 'reminder:' || r.id
        WHERE r.status IN ('pending', 'delivered')
          AND t.approval_status = 'approved'
          AND t.task_status != 'completed'
          AND m.workspace_id = ?
        ORDER BY
          CASE r.status WHEN 'delivered' THEN 0 ELSE 1 END,
          r.scheduled_at ASC
        """,
        (workspace.id,),
    ).fetchall()

    notifications = []
    upcoming = []
    overdue = []
    for row in rows:
        item = {
            "id": row["id"],
            "task_id": row["task_id"],
            "meeting_id": row["meeting_id"],
            "reminder_type": row["reminder_type"],
            "scheduled_at": row["scheduled_at"],
            "timezone": row["timezone"],
            "status": row["status"],
            "delivered_at": row["delivered_at"],
            "dismissed_at": row["dismissed_at"],
            "description": row["description"],
            "owner": row["owner"],
            "due_date": row["due_date"],
            "task_status": row["task_status"],
            "meeting_title": row["meeting_title"],
            "delivery_status": row["delivery_status"],
            "delivery_channel": row["delivery_channel"],
            "delivery_attempts": row["delivery_attempts"],
            "delivery_error": row["delivery_error"],
            "delivery_sent_at": row["delivery_sent_at"],
        }
        if row["status"] == "delivered":
            notifications.append(item)
        if row["due_date"] and row["due_date"] < today:
            overdue.append(item)
        elif row["due_date"] and row["due_date"] >= today:
            upcoming.append(item)

    return {
        "timezone": workspace_timezone(),
        "slack_configured": slack_service.is_configured,
        "notifications": notifications,
        "upcoming": upcoming,
        "overdue": overdue,
    }


@router.post("/reminders/{reminder_id}/retry-slack")
def retry_reminder_slack(
    reminder_id: str,
    request: Request,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> dict:
    slack_service = _get_slack_service(request)
    if not slack_service.is_configured:
        raise HTTPException(status_code=409, detail="Slack is not configured.")
    dedupe_key = f"reminder:{reminder_id}"
    row = connection.execute(
        """
        SELECT nd.id, nd.status
        FROM notification_deliveries nd
        JOIN reminders r ON r.id = nd.target_id
        JOIN tasks t ON t.id = r.task_id
        JOIN meetings m ON m.id = t.meeting_id
        WHERE nd.dedupe_key = ? AND m.workspace_id = ?
        """,
        (dedupe_key, workspace.id),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Slack delivery record not found for reminder.")
    if row["status"] == "sent":
        return {"status": "sent", "retried": False}
    now = datetime.now(timezone.utc).isoformat()
    with connection:
        connection.execute(
            """
            UPDATE notification_deliveries
            SET status = 'pending',
                attempts = 0,
                last_error = NULL,
                next_retry_at = NULL,
                updated_at = ?
            WHERE id = ? AND status IN ('failed', 'pending')
            """,
            (now, row["id"]),
        )
    process_pending_reminder_deliveries(
        request.app.state.database, slack_service, workspace_id=workspace.id
    )
    with connection:
        record_request_audit(
            connection,
            request,
            action="slack.reminder_retried",
            target_type="reminder",
            target_id=reminder_id,
            workspace_id=workspace.id,
        )
    updated = connection.execute(
        "SELECT status, channel, attempts, last_error, sent_at FROM notification_deliveries WHERE id = ?",
        (row["id"],),
    ).fetchone()
    return {
        "status": updated["status"],
        "channel": updated["channel"],
        "attempts": updated["attempts"],
        "last_error": updated["last_error"],
        "sent_at": updated["sent_at"],
    }


@router.post("/reminders/dismiss")
def dismiss_reminders(
    payload: ReminderDismiss,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> dict:
    if not payload.reminder_ids:
        raise HTTPException(status_code=422, detail="Provide reminder IDs.")
    now = datetime.now(timezone.utc).isoformat()
    placeholders = ",".join("?" for _ in payload.reminder_ids)
    cursor = connection.execute(
        f"""
        UPDATE reminders
        SET status = 'dismissed',
            dismissed_at = ?,
            updated_at = ?
        WHERE id IN ({placeholders})
          AND status = 'delivered'
          AND task_id IN (
              SELECT t.id FROM tasks t
              JOIN meetings m ON m.id = t.meeting_id
              WHERE m.workspace_id = ?
          )
        """,
        (now, now, *payload.reminder_ids, workspace.id),
    )
    connection.commit()
    return {"dismissed": cursor.rowcount}
