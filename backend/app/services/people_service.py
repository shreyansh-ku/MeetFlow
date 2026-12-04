import os
from datetime import datetime, timezone
import json
import sqlite3
from uuid import uuid4

from app.schemas.people import PersonCreate, PersonResponse, PersonSuggestion, PersonUpdate
from app.services.reminder_service import (
    reschedule_person_reminders,
    resume_person_future_reminders,
)


class PersonConflictError(ValueError):
    """Raised when reactivating a person clashes with an active person's name or alias."""


def row_to_person(row: sqlite3.Row) -> PersonResponse:
    aliases_raw = row["aliases"]
    aliases = json.loads(aliases_raw) if isinstance(aliases_raw, str) else list(aliases_raw or [])
    return PersonResponse(
        id=row["id"],
        display_name=row["display_name"],
        aliases=aliases,
        email=row["email"],
        timezone=row["timezone"],
        trello_member_id=row["trello_member_id"],
        slack_user_id=row["slack_user_id"],
        active=bool(row["active"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def _resolve_workspace_id(connection: sqlite3.Connection, workspace_id: str | None) -> str:
    if workspace_id:
        return workspace_id
    from app.db.database import backfill_default_workspace

    return backfill_default_workspace(connection)


def validate_person_uniqueness(
    connection: sqlite3.Connection,
    display_name: str,
    aliases: list[str],
    exclude_person_id: str | None = None,
    workspace_id: str | None = None,
    active_only: bool = True,
) -> None:
    norm_display = display_name.strip().casefold()
    norm_aliases = {a.strip().casefold() for a in aliases if a.strip()}

    if norm_display in norm_aliases:
        raise ValueError(f"Alias cannot be the same as display name '{display_name}'")

    conditions: list[str] = []
    params: list[object] = []
    if workspace_id is not None:
        conditions.append("workspace_id = ?")
        params.append(workspace_id)
    if active_only:
        conditions.append("active = 1")
    where_sql = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    rows = connection.execute(
        f"SELECT id, display_name, aliases FROM people{where_sql}",
        params,
    ).fetchall()
    for row in rows:
        if exclude_person_id and row["id"] == exclude_person_id:
            continue
        other_name = row["display_name"].strip().casefold()
        other_aliases_raw = row["aliases"]
        other_aliases = {
            a.strip().casefold()
            for a in (json.loads(other_aliases_raw) if isinstance(other_aliases_raw, str) else other_aliases_raw or [])
            if a.strip()
        }

        # Check new display_name against other display_name or aliases
        if norm_display == other_name:
            raise ValueError(f"A person with display name '{display_name}' already exists")
        if norm_display in other_aliases:
            raise ValueError(f"Display name '{display_name}' conflicts with an existing alias")

        # Check new aliases against other display_name or aliases
        for alias in aliases:
            a_norm = alias.strip().casefold()
            if a_norm == other_name:
                raise ValueError(f"Alias '{alias}' conflicts with an existing display name")
            if a_norm in other_aliases:
                raise ValueError(f"Alias '{alias}' is already used by another person")


def list_people(
    connection: sqlite3.Connection,
    active_only: bool = False,
    workspace_id: str | None = None,
) -> list[PersonResponse]:
    conditions: list[str] = []
    params: list[object] = []
    if workspace_id is not None:
        conditions.append("workspace_id = ?")
        params.append(workspace_id)
    if active_only:
        conditions.append("active = 1")
    where_sql = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    query = f"SELECT * FROM people{where_sql} ORDER BY display_name COLLATE NOCASE ASC"
    rows = connection.execute(query, params).fetchall()
    return [row_to_person(row) for row in rows]


def get_person(
    connection: sqlite3.Connection,
    person_id: str,
    workspace_id: str | None = None,
) -> PersonResponse | None:
    if workspace_id is not None:
        row = connection.execute(
            "SELECT * FROM people WHERE id = ? AND workspace_id = ?",
            (person_id, workspace_id),
        ).fetchone()
    else:
        row = connection.execute("SELECT * FROM people WHERE id = ?", (person_id,)).fetchone()
    return row_to_person(row) if row else None


def create_person(
    connection: sqlite3.Connection,
    payload: PersonCreate,
    workspace_id: str | None = None,
) -> PersonResponse:
    ws_id = _resolve_workspace_id(connection, workspace_id)
    validate_person_uniqueness(
        connection, payload.display_name, payload.aliases, workspace_id=ws_id
    )
    now = datetime.now(timezone.utc).isoformat()
    person_id = str(uuid4())
    connection.execute(
        """
        INSERT INTO people (
            id, workspace_id, display_name, aliases, email, timezone,
            trello_member_id, slack_user_id, active, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            person_id,
            ws_id,
            payload.display_name.strip(),
            json.dumps(payload.aliases),
            payload.email.strip() if payload.email else None,
            payload.timezone.strip() if payload.timezone else None,
            payload.trello_member_id.strip() if payload.trello_member_id else None,
            payload.slack_user_id.strip() if payload.slack_user_id else None,
            1 if payload.active else 0,
            now,
            now,
        ),
    )
    remap_tasks_and_decisions(connection, workspace_id=ws_id)
    created = get_person(connection, person_id, workspace_id=ws_id)
    assert created is not None
    return created


def update_person(
    connection: sqlite3.Connection,
    person_id: str,
    payload: PersonUpdate,
    workspace_id: str | None = None,
) -> PersonResponse:
    if workspace_id is not None:
        row = connection.execute(
            "SELECT * FROM people WHERE id = ? AND workspace_id = ?",
            (person_id, workspace_id),
        ).fetchone()
    else:
        row = connection.execute("SELECT * FROM people WHERE id = ?", (person_id,)).fetchone()
    if not row:
        raise KeyError(f"Person not found: {person_id}")
    existing = row_to_person(row)
    ws_id = row["workspace_id"]

    new_display = payload.display_name if payload.display_name is not None else existing.display_name
    new_aliases = payload.aliases if payload.aliases is not None else existing.aliases
    validate_person_uniqueness(
        connection,
        new_display,
        new_aliases,
        exclude_person_id=person_id,
        workspace_id=ws_id,
    )

    new_email = payload.email if payload.email is not None else existing.email
    new_timezone = payload.timezone if payload.timezone is not None else existing.timezone
    new_trello = payload.trello_member_id if payload.trello_member_id is not None else existing.trello_member_id
    new_slack = payload.slack_user_id if payload.slack_user_id is not None else existing.slack_user_id
    new_active = payload.active if payload.active is not None else existing.active
    now = datetime.now(timezone.utc).isoformat()

    connection.execute(
        """
        UPDATE people SET
            display_name = ?,
            aliases = ?,
            email = ?,
            timezone = ?,
            trello_member_id = ?,
            slack_user_id = ?,
            active = ?,
            updated_at = ?
        WHERE id = ?
        """,
        (
            new_display.strip(),
            json.dumps(new_aliases),
            new_email.strip() if new_email else None,
            new_timezone.strip() if new_timezone else None,
            new_trello.strip() if new_trello else None,
            new_slack.strip() if new_slack else None,
            1 if new_active else 0,
            now,
            person_id,
        ),
    )

    if new_active is False:
        connection.execute(
            """
            UPDATE reminders
            SET status = 'dismissed',
                dismissed_at = ?,
                updated_at = ?
            WHERE status = 'pending'
              AND task_id IN (SELECT id FROM tasks WHERE owner_person_id = ?)
            """,
            (now, now, person_id),
        )
    elif existing.active is False and new_active is True:
        resume_person_future_reminders(connection, person_id)
    elif payload.timezone is not None:
        reschedule_person_reminders(connection, person_id, new_timezone)

    remap_tasks_and_decisions(connection, workspace_id=ws_id)
    updated = get_person(connection, person_id, workspace_id=ws_id)
    assert updated is not None
    return updated


def deactivate_person(
    connection: sqlite3.Connection,
    person_id: str,
    workspace_id: str | None = None,
) -> PersonResponse:
    return update_person(
        connection, person_id, PersonUpdate(active=False), workspace_id=workspace_id
    )


def reactivate_person(
    connection: sqlite3.Connection,
    person_id: str,
    workspace_id: str | None = None,
) -> PersonResponse:
    if workspace_id is not None:
        row = connection.execute(
            "SELECT * FROM people WHERE id = ? AND workspace_id = ?",
            (person_id, workspace_id),
        ).fetchone()
    else:
        row = connection.execute("SELECT * FROM people WHERE id = ?", (person_id,)).fetchone()
    if not row:
        raise KeyError(f"Person not found: {person_id}")

    existing = row_to_person(row)
    if existing.active:
        return existing

    ws_id = row["workspace_id"]
    try:
        validate_person_uniqueness(
            connection,
            existing.display_name,
            existing.aliases,
            exclude_person_id=person_id,
            workspace_id=ws_id,
            active_only=True,
        )
    except ValueError as err:
        raise PersonConflictError(str(err)) from err

    now = datetime.now(timezone.utc).isoformat()
    connection.execute(
        "UPDATE people SET active = 1, updated_at = ? WHERE id = ?",
        (now, person_id),
    )
    resume_person_future_reminders(connection, person_id)
    remap_tasks_and_decisions(connection, workspace_id=ws_id)
    updated = get_person(connection, person_id, workspace_id=ws_id)
    assert updated is not None
    return updated


def resolve_person_mapping(
    connection: sqlite3.Connection,
    name: str | None,
    workspace_id: str | None = None,
) -> tuple[str | None, str]:
    """
    Maps an owner or speaker name to an active person ONLY by exact case-insensitive
    match on display_name or alias.
    Returns: (person_id, status) where status in ('mapped', 'unmapped', 'ambiguous').
    """
    if not name or not name.strip():
        return None, "unmapped"

    target = name.strip().casefold()
    if workspace_id is not None:
        rows = connection.execute(
            "SELECT id, display_name, aliases FROM people WHERE active = 1 AND workspace_id = ?",
            (workspace_id,),
        ).fetchall()
    else:
        rows = connection.execute(
            "SELECT id, display_name, aliases FROM people WHERE active = 1"
        ).fetchall()

    matches = []
    for row in rows:
        if row["display_name"].strip().casefold() == target:
            matches.append(row["id"])
            continue
        aliases_raw = row["aliases"]
        aliases = json.loads(aliases_raw) if isinstance(aliases_raw, str) else (aliases_raw or [])
        if any(a.strip().casefold() == target for a in aliases if a.strip()):
            matches.append(row["id"])

    if len(matches) == 1:
        return matches[0], "mapped"
    if len(matches) > 1:
        return None, "ambiguous"
    return None, "unmapped"


def remap_tasks_and_decisions(
    connection: sqlite3.Connection,
    workspace_id: str | None = None,
) -> None:
    """
    Updates owner_person_id and speaker_person_id on proposed tasks and decisions
    based on current active people in the roster. Never modifies approved or synced tasks.
    """
    # Remap tasks: ONLY proposed tasks that are not synced
    if workspace_id is not None:
        tasks = connection.execute(
            """
            SELECT t.id, t.owner, t.speaker_name, m.workspace_id
            FROM tasks t
            LEFT JOIN meetings m ON m.id = t.meeting_id
            WHERE t.approval_status = 'proposed'
              AND (t.external_sync_status IS NULL OR t.external_sync_status != 'synced')
              AND (m.workspace_id = ? OR m.id IS NULL)
            """,
            (workspace_id,),
        ).fetchall()
    else:
        tasks = connection.execute(
            """
            SELECT t.id, t.owner, t.speaker_name, m.workspace_id
            FROM tasks t
            LEFT JOIN meetings m ON m.id = t.meeting_id
            WHERE t.approval_status = 'proposed'
              AND (t.external_sync_status IS NULL OR t.external_sync_status != 'synced')
            """
        ).fetchall()
    for task in tasks:
        task_ws = task["workspace_id"] or workspace_id
        owner_id, _ = resolve_person_mapping(connection, task["owner"], workspace_id=task_ws)
        speaker_id, _ = resolve_person_mapping(
            connection, task["speaker_name"], workspace_id=task_ws
        )
        connection.execute(
            """
            UPDATE tasks SET
                owner_person_id = ?,
                speaker_person_id = ?
            WHERE id = ?
            """,
            (owner_id, speaker_id, task["id"]),
        )

    # Remap decisions
    if workspace_id is not None:
        decisions = connection.execute(
            """
            SELECT d.id, d.speaker_name, m.workspace_id
            FROM decisions d
            LEFT JOIN meetings m ON m.id = d.meeting_id
            WHERE (m.workspace_id = ? OR m.id IS NULL)
            """,
            (workspace_id,),
        ).fetchall()
    else:
        decisions = connection.execute(
            """
            SELECT d.id, d.speaker_name, m.workspace_id
            FROM decisions d
            LEFT JOIN meetings m ON m.id = d.meeting_id
            """
        ).fetchall()
    for dec in decisions:
        dec_ws = dec["workspace_id"] or workspace_id
        speaker_id, _ = resolve_person_mapping(
            connection, dec["speaker_name"], workspace_id=dec_ws
        )
        connection.execute(
            "UPDATE decisions SET speaker_person_id = ? WHERE id = ?",
            (speaker_id, dec["id"]),
        )


def get_roster_suggestions(
    connection: sqlite3.Connection,
    workspace_id: str | None = None,
) -> list[PersonSuggestion]:
    """
    Collects distinct unmapped owner and speaker names from tasks and decisions
    to suggest them to the user for adding to the roster.
    """
    candidate_names: dict[str, dict] = {}
    ws_filter = " AND m.workspace_id = ?" if workspace_id is not None else ""
    ws_params = (workspace_id,) if workspace_id is not None else ()

    # Check task owners
    rows = connection.execute(
        f"""
        SELECT t.owner, COUNT(*) as cnt
        FROM tasks t
        JOIN meetings m ON m.id = t.meeting_id
        WHERE t.owner IS NOT NULL AND TRIM(t.owner) != ''{ws_filter}
        GROUP BY t.owner
        """,
        ws_params,
    ).fetchall()
    for row in rows:
        name = row["owner"].strip()
        person_id, _ = resolve_person_mapping(connection, name, workspace_id=workspace_id)
        if not person_id:
            info = candidate_names.setdefault(name, {"count": 0, "sources": set()})
            info["count"] += row["cnt"]
            info["sources"].add("task_owner")

    # Check task speakers
    rows = connection.execute(
        f"""
        SELECT t.speaker_name, COUNT(*) as cnt
        FROM tasks t
        JOIN meetings m ON m.id = t.meeting_id
        WHERE t.speaker_name IS NOT NULL AND TRIM(t.speaker_name) != ''{ws_filter}
        GROUP BY t.speaker_name
        """,
        ws_params,
    ).fetchall()
    for row in rows:
        name = row["speaker_name"].strip()
        person_id, _ = resolve_person_mapping(connection, name, workspace_id=workspace_id)
        if not person_id:
            info = candidate_names.setdefault(name, {"count": 0, "sources": set()})
            info["count"] += row["cnt"]
            info["sources"].add("speaker")

    # Check decision speakers
    rows = connection.execute(
        f"""
        SELECT d.speaker_name, COUNT(*) as cnt
        FROM decisions d
        JOIN meetings m ON m.id = d.meeting_id
        WHERE d.speaker_name IS NOT NULL AND TRIM(d.speaker_name) != ''{ws_filter}
        GROUP BY d.speaker_name
        """,
        ws_params,
    ).fetchall()
    for row in rows:
        name = row["speaker_name"].strip()
        person_id, _ = resolve_person_mapping(connection, name, workspace_id=workspace_id)
        if not person_id:
            info = candidate_names.setdefault(name, {"count": 0, "sources": set()})
            info["count"] += row["cnt"]
            info["sources"].add("decision_speaker")

    suggestions = [
        PersonSuggestion(
            name=name,
            source_count=data["count"],
            sources=sorted(list(data["sources"])),
        )
        for name, data in candidate_names.items()
    ]
    suggestions.sort(key=lambda s: (-s.source_count, s.name.casefold()))
    return suggestions


def migrate_trello_member_ids_to_roster(
    connection: sqlite3.Connection,
    workspace_id: str | None = None,
) -> int:
    """
    Migrates existing owner-to-member mapping (TRELLO_OWNER_MEMBER_IDS env var)
    into the roster without breaking already synced cards.
    """
    configured_map = os.getenv("TRELLO_OWNER_MEMBER_IDS", "")
    if not configured_map or not configured_map.strip():
        return 0
    try:
        parsed = json.loads(configured_map)
        if not isinstance(parsed, dict):
            return 0
    except (json.JSONDecodeError, ValueError):
        return 0

    ws_id = _resolve_workspace_id(connection, workspace_id)
    migrated = 0
    now = datetime.now(timezone.utc).isoformat()
    for name, member_id in parsed.items():
        clean_name = str(name).strip()
        clean_member_id = str(member_id).strip()
        if not clean_name or not clean_member_id:
            continue
        person_id, _ = resolve_person_mapping(connection, clean_name, workspace_id=ws_id)
        if person_id:
            row = connection.execute("SELECT trello_member_id FROM people WHERE id = ?", (person_id,)).fetchone()
            if row and not row["trello_member_id"]:
                connection.execute(
                    "UPDATE people SET trello_member_id = ?, updated_at = ? WHERE id = ?",
                    (clean_member_id, now, person_id),
                )
                migrated += 1
        else:
            new_id = str(uuid4())
            connection.execute(
                """
                INSERT INTO people (
                    id, workspace_id, display_name, aliases, trello_member_id, active, created_at, updated_at
                ) VALUES (?, ?, ?, '[]', ?, 1, ?, ?)
                """,
                (new_id, ws_id, clean_name, clean_member_id, now, now),
            )
            migrated += 1

    if migrated > 0:
        remap_tasks_and_decisions(connection, workspace_id=ws_id)
    return migrated
