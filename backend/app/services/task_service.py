import sqlite3
import re
import unicodedata
from contextlib import closing
from datetime import datetime, timezone
from uuid import uuid4

from app.db.database import SQLiteDatabase
from app.schemas.analysis import MeetingAnalysis
from app.services.people_service import resolve_person_mapping


def insert_proposed_tasks(
    connection: sqlite3.Connection,
    meeting_id: str,
    analysis: MeetingAnalysis,
) -> None:
    meeting_row = connection.execute(
        "SELECT workspace_id FROM meetings WHERE id = ?",
        (meeting_id,),
    ).fetchone()
    meeting_workspace_id = meeting_row["workspace_id"] if meeting_row else None
    now = datetime.now(timezone.utc).isoformat()
    for index, item in enumerate(analysis.action_items):
        owner_person_id, _ = resolve_person_mapping(
            connection, item.owner, workspace_id=meeting_workspace_id
        )
        speaker_person_id, _ = resolve_person_mapping(
            connection, item.speaker_name, workspace_id=meeting_workspace_id
        )
        connection.execute(
            """
            INSERT INTO tasks (
                id, meeting_id, source_item_key, description, speaker_name,
                speaker_attribution_status, speaker_person_id, owner, owner_person_id,
                due_date, due_date_text, deadline_text,
                deadline_certainty, source_decision_id,
                evidence_text, confidence, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (meeting_id, source_item_key) DO NOTHING
            """,
            (
                str(uuid4()),
                meeting_id,
                f"action_item:{index}",
                item.description,
                item.speaker_name,
                item.speaker_attribution_status,
                speaker_person_id,
                item.owner,
                owner_person_id,
                item.due_date.isoformat() if item.due_date else None,
                item.due_date_text,
                item.deadline_text or item.due_date_text,
                item.deadline_certainty,
                source_decision_id_for_quote(
                    connection,
                    meeting_id,
                    item.evidence_text,
                ),
                item.evidence_text,
                item.confidence,
                now,
                now,
            ),
        )


def source_decision_id_for_quote(
    connection: sqlite3.Connection,
    meeting_id: str,
    evidence_text: str,
) -> str | None:
    target_quote = normalize_quote(evidence_text)
    if not target_quote:
        return None
    matches = [
        row["id"]
        for row in connection.execute(
            "SELECT id, source_quote FROM decisions WHERE meeting_id = ?",
            (meeting_id,),
        ).fetchall()
        if normalize_quote(row["source_quote"]) == target_quote
    ]
    return matches[0] if len(matches) == 1 else None


def normalize_quote(value: str) -> str:
    return re.sub(
        r"\s+",
        " ",
        unicodedata.normalize("NFKC", value),
    ).strip().casefold()


def backfill_proposed_tasks(database: SQLiteDatabase) -> None:
    with closing(database.connect()) as connection:
        workspace_ids: list[str | None] = [
            row["id"]
            for row in connection.execute(
                "SELECT id FROM workspaces ORDER BY created_at ASC"
            ).fetchall()
        ]
        workspace_ids.append(None)
        for ws_id in workspace_ids:
            ws_filter = "workspace_id = ?" if ws_id is not None else "workspace_id IS NULL"
            params = (ws_id,) if ws_id is not None else ()
            rows = connection.execute(
                f"""
                SELECT id, analysis_json
                FROM meetings
                WHERE {ws_filter}
                  AND analysis_status = 'completed'
                  AND analysis_json IS NOT NULL
                """,
                params,
            ).fetchall()
            with connection:
                for row in rows:
                    analysis = MeetingAnalysis.model_validate_json(row["analysis_json"])
                    insert_proposed_tasks(connection, row["id"], analysis)


def backfill_task_decision_links(database: SQLiteDatabase) -> None:
    with closing(database.connect()) as connection:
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
                SELECT t.id, t.meeting_id, t.evidence_text
                FROM tasks t
                JOIN meetings m ON m.id = t.meeting_id
                WHERE t.source_decision_id IS NULL
                  AND {ws_filter}
                """,
                params,
            ).fetchall()
            with connection:
                for row in rows:
                    decision_id = source_decision_id_for_quote(
                        connection,
                        row["meeting_id"],
                        row["evidence_text"],
                    )
                    if decision_id:
                        connection.execute(
                            "UPDATE tasks SET source_decision_id = ? "
                            "WHERE id = ? AND source_decision_id IS NULL",
                            (decision_id, row["id"]),
                        )
