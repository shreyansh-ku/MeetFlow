from datetime import date, datetime, timezone
from sqlite3 import Row

from app.db.database import SQLiteDatabase
from app.services.reminder_service import (
    reconcile_reminders,
    reminder_utc,
    schedule_task_reminders,
)


def test_timezone_schedule_is_stable_across_dst(tmp_path) -> None:
    utc_before = reminder_utc(date(2026, 12, 4), "America/New_York", "before_due")
    utc_due = reminder_utc(date(2026, 12, 4), "America/New_York", "due_today")

    assert utc_before == datetime(2026, 12, 3, 14, tzinfo=timezone.utc)
    assert utc_due == datetime(2026, 12, 4, 14, tzinfo=timezone.utc)


def test_reminders_are_unique_and_completed_tasks_are_suppressed(tmp_path) -> None:
    database = SQLiteDatabase(tmp_path / "reminders.db")
    database.initialize()
    with database.connect() as connection:
        connection.execute(
            """
            INSERT INTO meetings (id, title, transcript, analysis_status, created_at)
            VALUES ('meeting-1', 'Planning', 'A: Task', 'completed', ?)
            """,
            ("2026-12-01T10:00:00+00:00",),
        )
        connection.execute(
            """
            INSERT INTO tasks (
                id, meeting_id, source_item_key, description, owner,
                due_date, evidence_text, confidence, approval_status,
                task_status, created_at, updated_at
            ) VALUES (
                'task-1', 'meeting-1', 'action_item:0', 'Send notes', 'Mina',
                '2026-12-04', 'Mina: I will send notes.', 'high',
                'approved', 'pending', '2026-12-01T10:00:00+00:00',
                '2026-12-01T10:00:00+00:00'
            )
            """,
        )
        schedule_task_reminders(connection, "task-1", date(2026, 12, 4), "UTC")
        schedule_task_reminders(connection, "task-1", date(2026, 12, 4), "UTC")
        count = connection.execute(
            "SELECT COUNT(*) AS count FROM reminders WHERE task_id = 'task-1'"
        ).fetchone()["count"]
        assert count == 2
        connection.execute(
            "UPDATE tasks SET task_status = 'completed' WHERE id = 'task-1'"
        )
        connection.commit()

    delivered = reconcile_reminders(
        database,
        datetime(2026, 12, 5, tzinfo=timezone.utc),
    )
    assert delivered == 0
    with database.connect() as connection:
        statuses = [
            row["status"]
            for row in connection.execute(
                "SELECT status FROM reminders WHERE task_id = 'task-1'"
            ).fetchall()
        ]
    assert statuses == ["dismissed", "dismissed"]


def test_resolved_phrase_task_creates_no_duplicate_reminders(tmp_path) -> None:
    database = SQLiteDatabase(tmp_path / "resolved-reminders.db")
    database.initialize()
    with database.connect() as connection:
        connection.execute(
            """
            INSERT INTO meetings (id, title, transcript, analysis_status, created_at)
            VALUES ('meeting-2', 'Planning', 'A: Task', 'completed', ?)
            """,
            ("2026-11-20T10:00:00+00:00",),
        )
        connection.execute(
            """
            INSERT INTO tasks (
                id, meeting_id, source_item_key, description, owner,
                due_date, deadline_text, deadline_certainty, evidence_text,
                confidence, approval_status, task_status, created_at, updated_at
            ) VALUES (
                'task-2', 'meeting-2', 'action_item:0', 'Send notes', 'Mina',
                '2026-11-27', 'next Friday', 'resolved', 'Mina: I will send notes.',
                'high', 'approved', 'pending', '2026-11-20T10:00:00+00:00',
                '2026-11-20T10:00:00+00:00'
            )
            """,
        )
        schedule_task_reminders(
            connection,
            "task-2",
            date(2026, 11, 27),
            "America/New_York",
        )
        schedule_task_reminders(
            connection,
            "task-2",
            date(2026, 11, 27),
            "America/New_York",
        )
        count = connection.execute(
            "SELECT COUNT(*) AS count FROM reminders WHERE task_id = 'task-2'"
        ).fetchone()["count"]
        connection.commit()

    assert count == 2
