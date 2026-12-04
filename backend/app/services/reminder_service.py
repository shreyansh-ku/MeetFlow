import os
import sqlite3
from datetime import date, datetime, time, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def workspace_timezone() -> str:
    configured = os.getenv("REMINDER_TIMEZONE", "UTC").strip()
    try:
        ZoneInfo(configured)
        return configured
    except ZoneInfoNotFoundError:
        return "UTC"


def reminder_utc(due_date: date, timezone_name: str, reminder_type: str) -> datetime:
    local_timezone = ZoneInfo(timezone_name)
    offset = timedelta(days=1) if reminder_type == "before_due" else timedelta()
    local_day = datetime.combine(due_date - offset, time(hour=9))
    return local_day.replace(tzinfo=local_timezone).astimezone(timezone.utc)


def resolve_task_timezone(connection: sqlite3.Connection, task_id: str) -> str:
    row = connection.execute(
        """
        SELECT p.timezone, p.active
        FROM tasks t
        JOIN people p ON p.id = t.owner_person_id
        WHERE t.id = ?
        """,
        (task_id,),
    ).fetchone()
    if row and row["active"] and row["timezone"]:
        return row["timezone"]
    return workspace_timezone()


def reschedule_person_reminders(
    connection: sqlite3.Connection,
    person_id: str,
    new_timezone: str | None = None,
) -> int:
    tz = new_timezone or workspace_timezone()
    now_iso = datetime.now(timezone.utc).isoformat()
    rows = connection.execute(
        """
        SELECT r.id, r.reminder_type, t.due_date
        FROM reminders r
        JOIN tasks t ON t.id = r.task_id
        WHERE t.owner_person_id = ?
          AND r.status = 'pending'
          AND t.due_date IS NOT NULL
        """,
        (person_id,),
    ).fetchall()

    rescheduled = 0
    for r in rows:
        due_date = date.fromisoformat(r["due_date"])
        new_scheduled = reminder_utc(due_date, tz, r["reminder_type"])
        connection.execute(
            """
            UPDATE reminders
            SET scheduled_at = ?, timezone = ?, updated_at = ?
            WHERE id = ? AND status = 'pending'
            """,
            (new_scheduled.isoformat(), tz, now_iso, r["id"]),
        )
        rescheduled += 1
    return rescheduled


def schedule_task_reminders(
    connection: sqlite3.Connection,
    task_id: str,
    due_date: date,
    timezone_name: str | None = None,
    resume_dismissed: bool = False,
) -> None:
    owner_info = connection.execute(
        """
        SELECT p.active
        FROM tasks t
        JOIN people p ON p.id = t.owner_person_id
        WHERE t.id = ?
        """,
        (task_id,),
    ).fetchone()
    if owner_info and not owner_info["active"]:
        return

    resolved_timezone = timezone_name or resolve_task_timezone(connection, task_id)
    now = datetime.now(timezone.utc).isoformat()
    resume_flag = 1 if resume_dismissed else 0
    for reminder_type in ("before_due", "due_today"):
        scheduled_at = reminder_utc(due_date, resolved_timezone, reminder_type)
        reminder_key = f"{due_date.isoformat()}:{reminder_type}"
        connection.execute(
            """
            INSERT INTO reminders (
                id, task_id, reminder_key, reminder_type, scheduled_at,
                timezone, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)
            ON CONFLICT(task_id, reminder_key) DO UPDATE SET
                scheduled_at = excluded.scheduled_at,
                timezone = excluded.timezone,
                status = CASE
                    WHEN ? = 1 AND reminders.status = 'dismissed' AND reminders.delivered_at IS NULL THEN 'pending'
                    WHEN reminders.status = 'dismissed' THEN 'dismissed'
                    ELSE reminders.status
                END,
                dismissed_at = CASE
                    WHEN ? = 1 AND reminders.status = 'dismissed' AND reminders.delivered_at IS NULL THEN NULL
                    ELSE reminders.dismissed_at
                END,
                updated_at = excluded.updated_at
            """,
            (
                str(uuid4()),
                task_id,
                reminder_key,
                reminder_type,
                scheduled_at.isoformat(),
                resolved_timezone,
                now,
                now,
                resume_flag,
                resume_flag,
            ),
        )


def resume_person_future_reminders(
    connection: sqlite3.Connection,
    person_id: str,
    today: date | None = None,
) -> int:
    """Resume or schedule reminders for a reactivated person's future incomplete approved tasks."""
    today_value = (today or date.today()).isoformat()
    rows = connection.execute(
        """
        SELECT id, due_date
        FROM tasks
        WHERE owner_person_id = ?
          AND approval_status = 'approved'
          AND task_status != 'completed'
          AND due_date IS NOT NULL
          AND due_date >= ?
        """,
        (person_id, today_value),
    ).fetchall()
    for row in rows:
        schedule_task_reminders(
            connection,
            row["id"],
            date.fromisoformat(row["due_date"]),
            resume_dismissed=True,
        )
    return len(rows)


def backfill_task_reminders(
    database,
) -> None:
    with database.connect() as connection:
        workspace_ids: list[str | None] = [
            row["id"]
            for row in connection.execute(
                "SELECT id FROM workspaces ORDER BY created_at ASC"
            ).fetchall()
        ]
        workspace_ids.append(None)
        for ws_id in workspace_ids:
            ws_filter = "m.workspace_id = ?" if ws_id is not None else "m.workspace_id IS NULL"
            params = (ws_id,) if ws_id is not None else ()
            rows = connection.execute(
                f"""
                SELECT t.id, t.due_date
                FROM tasks t
                JOIN meetings m ON m.id = t.meeting_id
                WHERE {ws_filter}
                  AND t.approval_status = 'approved'
                  AND t.task_status != 'completed'
                  AND t.due_date IS NOT NULL
                """,
                params,
            ).fetchall()
            for row in rows:
                schedule_task_reminders(
                    connection,
                    row["id"],
                    date.fromisoformat(row["due_date"]),
                )
        connection.commit()


def reconcile_reminders(
    database,
    now: datetime | None = None,
    slack_service=None,
    workspace_id: str | None = None,
) -> int:
    from app.services.slack_service import (
        SlackDeliveryService,
        ensure_reminder_delivery_record,
        process_pending_reminder_deliveries,
    )

    current = now or datetime.now(timezone.utc)
    current_iso = current.isoformat()
    service = slack_service or SlackDeliveryService.from_environment()
    delivered_count = 0
    with database.connect() as connection:
        if workspace_id is not None:
            workspace_ids: list[str | None] = [workspace_id]
        else:
            ws_rows = connection.execute(
                "SELECT id FROM workspaces ORDER BY created_at ASC"
            ).fetchall()
            workspace_ids = [*[r["id"] for r in ws_rows], None]

        with connection:
            for ws_id in workspace_ids:
                ws_task_filter = (
                    "AND m.workspace_id = ?"
                    if ws_id is not None
                    else "AND m.workspace_id IS NULL"
                )
                ws_params = (ws_id,) if ws_id is not None else ()
                connection.execute(
                    f"""
                    UPDATE reminders
                    SET status = 'dismissed',
                        dismissed_at = ?,
                        updated_at = ?
                    WHERE status = 'pending'
                      AND task_id IN (
                          SELECT t.id FROM tasks t
                          JOIN meetings m ON m.id = t.meeting_id
                          LEFT JOIN people p ON p.id = t.owner_person_id
                          WHERE (t.approval_status != 'approved'
                                 OR t.task_status = 'completed'
                                 OR p.active = 0)
                            {ws_task_filter}
                      )
                    """,
                    (current_iso, current_iso, *ws_params),
                )
                rows = connection.execute(
                    f"""
                    SELECT r.id, t.owner_person_id, t.owner, p.slack_user_id, m.workspace_id
                    FROM reminders r
                    JOIN tasks t ON t.id = r.task_id
                    JOIN meetings m ON m.id = t.meeting_id
                    LEFT JOIN people p ON p.id = t.owner_person_id
                    WHERE r.status = 'pending'
                      AND r.scheduled_at <= ?
                      AND t.approval_status = 'approved'
                      AND t.task_status != 'completed'
                      {ws_task_filter}
                    ORDER BY r.scheduled_at
                    """,
                    (current_iso, *ws_params),
                ).fetchall()
                for row in rows:
                    cursor = connection.execute(
                        """
                        UPDATE reminders
                        SET status = 'delivered',
                            delivered_at = ?,
                            updated_at = ?
                        WHERE id = ? AND status = 'pending'
                        """,
                        (current_iso, current_iso, row["id"]),
                    )
                    if cursor.rowcount == 1 and service.is_configured:
                        channel, _ = service.resolve_route(row["slack_user_id"], row["owner"])
                        ensure_reminder_delivery_record(
                            connection,
                            reminder_id=row["id"],
                            person_id=row["owner_person_id"],
                            channel=channel,
                            now_iso=current_iso,
                            workspace_id=row["workspace_id"],
                        )
                delivered_count += len(rows)

    if service.is_configured:
        process_pending_reminder_deliveries(
            database, service, now=current, workspace_id=workspace_id
        )

    return delivered_count
