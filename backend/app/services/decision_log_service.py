import sqlite3
from datetime import date, datetime

from app.schemas.decision_log import DecisionLogItem, DecisionLogResponse


def list_decisions(
    connection: sqlite3.Connection,
    *,
    workspace_id: str | None = None,
    search: str | None = None,
    project_id: str | None = None,
    unscoped: bool = False,
    status: str | None = None,
    meeting_id: str | None = None,
    decision_id: str | None = None,
    page: int = 1,
    page_size: int = 25,
) -> DecisionLogResponse:
    conditions: list[str] = []
    values: list[str | int] = []
    if workspace_id is not None:
        conditions.append("m.workspace_id = ?")
        values.append(workspace_id)
    if project_id is not None:
        conditions.append("d.project_id = ?")
        values.append(project_id)
    elif unscoped:
        conditions.append("d.project_id IS NULL")
    if status is not None:
        conditions.append("d.status = ?")
        values.append(status)
    if meeting_id is not None:
        conditions.append("d.meeting_id = ?")
        values.append(meeting_id)
    if decision_id is not None:
        conditions.append("d.id = ?")
        values.append(decision_id)
    normalized_search = search.strip() if search else ""
    if normalized_search:
        escaped_search = (
            normalized_search.replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        conditions.append(
            "(d.text LIKE ? ESCAPE '\\' OR d.source_quote LIKE ? ESCAPE '\\')"
        )
        pattern = f"%{escaped_search}%"
        values.extend((pattern, pattern))

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    total = connection.execute(
        f"""
        SELECT COUNT(*) AS total
        FROM decisions d
        JOIN meetings m ON m.id = d.meeting_id
        {where_clause}
        """,
        values,
    ).fetchone()["total"]
    offset = (page - 1) * page_size
    rows = connection.execute(
        f"""
        SELECT d.id, d.text, d.topic, d.project_id, d.source_quote,
               d.speaker_name, d.speaker_person_id, d.meeting_id, d.meeting_date, d.status,
               d.superseded_by_decision_id, d.created_at,
               m.title AS meeting_title, m.created_at AS meeting_created_at,
               replacement.text AS superseded_by_decision_text,
               replacement.meeting_date AS replacement_meeting_date,
               replacement_meeting.created_at AS replacement_created_at
        FROM decisions d
        JOIN meetings m ON m.id = d.meeting_id
        LEFT JOIN decisions replacement
               ON replacement.id = d.superseded_by_decision_id
        LEFT JOIN meetings replacement_meeting
               ON replacement_meeting.id = replacement.meeting_id
        {where_clause}
        ORDER BY COALESCE(d.meeting_date, substr(m.created_at, 1, 10)) DESC,
                 m.created_at DESC, d.created_at DESC, d.id DESC
        LIMIT ? OFFSET ?
        """,
        [*values, page_size, offset],
    ).fetchall()
    items = [
        DecisionLogItem(
            id=row["id"],
            text=row["text"],
            topic=row["topic"],
            project_id=row["project_id"],
            source_quote=row["source_quote"],
            speaker_name=row["speaker_name"],
            speaker_person_id=row["speaker_person_id"] if "speaker_person_id" in row.keys() else None,
            speaker_roster_status="mapped" if ("speaker_person_id" in row.keys() and row["speaker_person_id"]) else ("unmapped" if row["speaker_name"] else None),
            meeting_id=row["meeting_id"],
            meeting_title=row["meeting_title"],
            meeting_date=_date_or_none(row["meeting_date"]),
            status=row["status"],
            superseded_by_decision_id=row["superseded_by_decision_id"],
            superseded_by_decision_text=row["superseded_by_decision_text"],
            superseded_by_date=_date_or_none(
                row["replacement_meeting_date"]
                or (
                    row["replacement_created_at"][:10]
                    if row["replacement_created_at"]
                    else None
                )
            ),
            created_at=datetime.fromisoformat(row["created_at"]),
        )
        for row in rows
    ]
    return DecisionLogResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        pages=(total + page_size - 1) // page_size,
    )


def _date_or_none(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None
