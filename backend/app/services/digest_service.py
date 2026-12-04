import json
import os
import re
import sqlite3
from datetime import date, datetime, timedelta

from app.schemas.analysis import MeetingAnalysis
from app.services.reminder_service import workspace_timezone

_CHANGE_COMPARISON_TYPES = {
    "possible_deadline_change",
    "possible_owner_change",
    "possible_conflict",
}


def _clean_line(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _truncate_text(text: str | None, limit: int = 140) -> str:
    cleaned = _clean_line(text)
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def _evidence_label(evidence: dict) -> str:
    desc = _clean_line(evidence.get("description"))
    due = evidence.get("due_date") or evidence.get("due_date_text") or evidence.get("deadline_text")
    owner = _clean_line(evidence.get("owner"))
    parts = [p for p in (desc, f"due {due}" if due else "", owner) if p]
    return " · ".join(parts) if parts else "Item"


def _is_identical_comparison(earlier: dict, current: dict) -> bool:
    return (
        _clean_line(earlier.get("description")).casefold()
        == _clean_line(current.get("description")).casefold()
        and _clean_line(earlier.get("owner")).casefold()
        == _clean_line(current.get("owner")).casefold()
        and (earlier.get("due_date") or None) == (current.get("due_date") or None)
    )


def monday_for(date_value: date) -> date:
    return date_value - timedelta(days=date_value.weekday())


def build_weekly_digest(
    connection: sqlite3.Connection,
    week_start: date,
    today: date | None = None,
    workspace_id: str | None = None,
) -> dict:
    today_value = today or date.today()
    week_end = week_start + timedelta(days=6)
    owner_map: dict[str, dict] = {}
    ws_params = (workspace_id,) if workspace_id is not None else ()

    def owner_section_by_person(
        owner_person_id: str | None,
        person_display_name: str | None,
        owner_text: str | None,
    ) -> dict:
        if owner_person_id:
            key = f"person:{owner_person_id}"
            label = person_display_name or owner_text or "Unknown"
        elif owner_text and owner_text.strip():
            key = "__not_in_roster__"
            label = "Not in roster"
        else:
            key = "__unassigned__"
            label = "Unassigned"
        if key not in owner_map:
            owner_map[key] = {
                "owner": label,
                "person_id": owner_person_id,
                "slack_user_id": None,
                "delivery": None,
                "assigned": [],
                "completed": [],
                "pending": [],
                "upcoming": [],
                "overdue": [],
                "decisions": [],
                "changed_commitments": [],
                "unresolved_conflicts": [],
            }
        return owner_map[key]

    if workspace_id is not None:
        people_rows = connection.execute(
            "SELECT id, display_name, aliases, slack_user_id FROM people WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchall()
    else:
        people_rows = connection.execute(
            "SELECT id, display_name, aliases, slack_user_id FROM people"
        ).fetchall()
    name_to_person: dict[str, tuple[str, str]] = {}
    person_slack_ids: dict[str, str | None] = {}
    for p_row in people_rows:
        p_id = p_row["id"]
        p_name = p_row["display_name"]
        person_slack_ids[p_id] = p_row["slack_user_id"]
        name_to_person[p_name.strip().casefold()] = (p_id, p_name)
        aliases_raw = p_row["aliases"]
        aliases = json.loads(aliases_raw) if isinstance(aliases_raw, str) else (aliases_raw or [])
        for alias in aliases:
            if alias and alias.strip():
                name_to_person[alias.strip().casefold()] = (p_id, p_name)

    def owner_section(owner: str | None) -> dict:
        if owner and owner.strip():
            matched = name_to_person.get(owner.strip().casefold())
            if matched:
                return owner_section_by_person(matched[0], matched[1], owner)
        return owner_section_by_person(None, None, owner)

    ws_m_filter = " AND m.workspace_id = ?" if workspace_id is not None else ""
    task_rows = connection.execute(
        f"""
        SELECT t.id, t.meeting_id, t.description, t.owner, t.due_date,
               t.task_status, t.approval_status, t.updated_at,
               t.owner_person_id,
               m.title AS meeting_title,
               p.display_name AS person_display_name
        FROM tasks t
        JOIN meetings m ON m.id = t.meeting_id
        LEFT JOIN people p ON p.id = t.owner_person_id
        WHERE t.approval_status = 'approved'{ws_m_filter}
        """,
        ws_params,
    ).fetchall()

    for row in task_rows:
        try:
            activity_date = date.fromisoformat(row["updated_at"][:10])
        except (TypeError, ValueError):
            activity_date = None
        due_date = date.fromisoformat(row["due_date"]) if row["due_date"] else None
        if not (
            (activity_date and week_start <= activity_date <= week_end)
            or (due_date and week_start <= due_date <= week_end)
            or (row["task_status"] != "completed" and due_date and due_date < today_value)
        ):
            continue
        section = owner_section_by_person(
            row["owner_person_id"],
            row["person_display_name"],
            row["owner"],
        )
        item = {
            "id": row["id"],
            "meeting_id": row["meeting_id"],
            "meeting_title": row["meeting_title"],
            "description": row["description"],
            "owner": row["owner"],
            "due_date": row["due_date"],
            "task_status": row["task_status"],
        }
        section["assigned"].append(item)
        if row["task_status"] == "completed":
            section["completed"].append(item)
        else:
            section["pending"].append(item)
            if row["due_date"]:
                due_date = date.fromisoformat(row["due_date"])
                if due_date < today_value:
                    section["overdue"].append(item)
                elif due_date <= week_end:
                    section["upcoming"].append(item)

    # 1. Decisions: prefer decisions table (only active/excepted); fallback to analysis_json for unindexed legacy meetings
    indexed_meeting_ids: set[str] = set()
    ws_m_where = "WHERE m.workspace_id = ?" if workspace_id is not None else ""
    decision_rows = connection.execute(
        f"""
        SELECT d.id, d.meeting_id, d.text, d.source_quote, d.speaker_name,
               d.speaker_person_id, d.status, d.normalized_text,
               m.title AS meeting_title, m.meeting_date, m.created_at AS meeting_created_at,
               p.display_name AS person_display_name
        FROM decisions d
        JOIN meetings m ON m.id = d.meeting_id
        LEFT JOIN people p ON p.id = d.speaker_person_id
        {ws_m_where}
        """,
        ws_params,
    ).fetchall()
    for row in decision_rows:
        indexed_meeting_ids.add(row["meeting_id"])
        if row["status"] not in ("active", "excepted"):
            continue
        activity_date = (
            date.fromisoformat(row["meeting_date"])
            if row["meeting_date"]
            else date.fromisoformat(row["meeting_created_at"][:10])
        )
        if not (week_start <= activity_date <= week_end):
            continue
        if row["speaker_person_id"]:
            section = owner_section_by_person(
                row["speaker_person_id"],
                row["person_display_name"] or row["speaker_name"],
                row["speaker_name"],
            )
        else:
            section = owner_section(row["speaker_name"])
        section["decisions"].append(
            {
                "id": row["id"],
                "meeting_id": row["meeting_id"],
                "meeting_title": row["meeting_title"],
                "decision": row["text"],
                "evidence_text": row["source_quote"],
                "speaker_name": row["speaker_name"],
                "status": row["status"],
            }
        )

    ws_plain_filter = " AND workspace_id = ?" if workspace_id is not None else ""
    meeting_rows = connection.execute(
        f"""
        SELECT id, title, meeting_date, created_at, analysis_json
        FROM meetings
        WHERE analysis_status = 'completed' AND analysis_json IS NOT NULL{ws_plain_filter}
        """,
        ws_params,
    ).fetchall()
    for row in meeting_rows:
        if row["id"] in indexed_meeting_ids:
            continue
        activity_date = (
            date.fromisoformat(row["meeting_date"])
            if row["meeting_date"]
            else date.fromisoformat(row["created_at"][:10])
        )
        if not (week_start <= activity_date <= week_end):
            continue
        try:
            analysis = MeetingAnalysis.model_validate_json(row["analysis_json"])
        except Exception:
            continue
        for decision in analysis.decisions:
            section = owner_section(decision.speaker_name)
            section["decisions"].append(
                {
                    "meeting_id": row["id"],
                    "meeting_title": row["title"],
                    "decision": decision.decision,
                    "evidence_text": decision.evidence_text,
                    "speaker_name": decision.speaker_name,
                }
            )

    # Build lookup of decision pairs covered by conflict_findings (prefer conflict_findings as source of truth)
    finding_pair_status: dict[tuple[str, str, str, str], str] = {}
    ws_nd_where = "WHERE nm.workspace_id = ?" if workspace_id is not None else ""
    for f_row in connection.execute(
        f"""
        SELECT f.resolution_status,
               nd.meeting_id AS new_meeting_id, ed.meeting_id AS earlier_meeting_id,
               nd.text AS new_text, ed.text AS earlier_text
        FROM conflict_findings f
        JOIN decisions nd ON nd.id = f.new_decision_id
        JOIN meetings nm ON nm.id = nd.meeting_id
        JOIN decisions ed ON ed.id = f.earlier_decision_id
        {ws_nd_where}
        """,
        ws_params,
    ).fetchall():
        key = (
            f_row["new_meeting_id"],
            f_row["earlier_meeting_id"],
            _clean_line(f_row["new_text"]).casefold(),
            _clean_line(f_row["earlier_text"]).casefold(),
        )
        finding_pair_status[key] = f_row["resolution_status"]

    ws_cm_where = "WHERE cm.workspace_id = ?" if workspace_id is not None else ""
    comparison_rows = connection.execute(
        f"""
        SELECT c.id, c.current_meeting_id, c.earlier_meeting_id, c.comparison_type, c.explanation,
               c.review_decision, c.uncertainty,
               c.current_evidence_json, c.earlier_evidence_json,
               cm.title AS current_title, cm.created_at AS current_created_at,
               cm.meeting_date AS current_meeting_date, cm.project_id AS current_project_id,
               em.project_id AS earlier_project_id
        FROM comparisons c
        JOIN meetings cm ON cm.id = c.current_meeting_id
        JOIN meetings em ON em.id = c.earlier_meeting_id
        {ws_cm_where}
        """,
        ws_params,
    ).fetchall()
    for row in comparison_rows:
        if (
            row["current_project_id"] is not None
            and row["earlier_project_id"] is not None
            and row["current_project_id"] != row["earlier_project_id"]
        ):
            continue
        activity_date = (
            date.fromisoformat(row["current_meeting_date"])
            if row["current_meeting_date"]
            else date.fromisoformat(row["current_created_at"][:10])
        )
        if not (week_start <= activity_date <= week_end):
            continue
        try:
            current = json.loads(row["current_evidence_json"])
            earlier = json.loads(row["earlier_evidence_json"])
        except json.JSONDecodeError:
            continue

        # Prefer conflict_findings as source of truth for decision pairs
        pair_key = (
            row["current_meeting_id"],
            row["earlier_meeting_id"],
            _clean_line(current.get("description")).casefold(),
            _clean_line(earlier.get("description")).casefold(),
        )
        if pair_key in finding_pair_status:
            continue

        owner = current.get("owner") or current.get("speaker_name")
        section = owner_section(owner)
        summary = f"{_truncate_text(_evidence_label(earlier), 60)} vs {_truncate_text(_evidence_label(current), 60)}"
        truncated_reason = _truncate_text(row["explanation"], 140)
        item = {
            "id": row["id"],
            "meeting_id": row["current_meeting_id"],
            "meeting_title": row["current_title"],
            "comparison_type": row["comparison_type"],
            "summary": summary,
            "description": f"{summary} — {truncated_reason}" if truncated_reason else summary,
            "explanation": truncated_reason,
            "uncertainty": row["uncertainty"],
            "review_decision": row["review_decision"],
        }
        if row["review_decision"] == "accept_new":
            section["changed_commitments"].append(item)
        if (
            row["review_decision"] in ("pending", "review_later")
            and row["comparison_type"] in _CHANGE_COMPARISON_TYPES
            and not _is_identical_comparison(earlier, current)
        ):
            section["unresolved_conflicts"].append(item)

    ws_nm_filter = " AND nm.workspace_id = ?" if workspace_id is not None else ""
    conflict_rows = connection.execute(
        f"""
        SELECT f.id, f.classification, f.reason, f.new_speaker_name,
               nd.meeting_id, nd.text AS new_text, nd.speaker_name AS nd_speaker,
               nd.speaker_person_id,
               ed.text AS earlier_text,
               nm.title AS meeting_title, nm.meeting_date, nm.created_at AS meeting_created_at
        FROM conflict_findings f
        JOIN decisions nd ON nd.id = f.new_decision_id
        JOIN decisions ed ON ed.id = f.earlier_decision_id
        JOIN meetings nm ON nm.id = nd.meeting_id
        WHERE f.resolution_status = 'unresolved'
          AND f.hidden = 0
          AND f.classification IN ('contradicts', 'supersedes')
          {ws_nm_filter}
        """,
        ws_params,
    ).fetchall()
    for row in conflict_rows:
        activity_date = (
            date.fromisoformat(row["meeting_date"])
            if row["meeting_date"]
            else date.fromisoformat(row["meeting_created_at"][:10])
        )
        if not (week_start <= activity_date <= week_end):
            continue
        speaker_name = row["new_speaker_name"] or row["nd_speaker"]
        if row["speaker_person_id"]:
            p_row = connection.execute(
                "SELECT display_name FROM people WHERE id = ?",
                (row["speaker_person_id"],),
            ).fetchone()
            section = owner_section_by_person(
                row["speaker_person_id"],
                p_row["display_name"] if p_row else speaker_name,
                speaker_name,
            )
        else:
            section = owner_section(speaker_name)
        summary = f"{_truncate_text(row['earlier_text'], 60)} vs {_truncate_text(row['new_text'], 60)}"
        truncated_reason = _truncate_text(row["reason"], 140)
        section["unresolved_conflicts"].append(
            {
                "id": row["id"],
                "meeting_id": row["meeting_id"],
                "meeting_title": row["meeting_title"],
                "comparison_type": row["classification"],
                "summary": summary,
                "description": f"{summary} — {truncated_reason}" if truncated_reason else summary,
                "explanation": truncated_reason,
                "uncertainty": None,
                "review_decision": "unresolved",
            }
        )

    week_iso = week_start.isoformat()
    if workspace_id is not None:
        delivery_rows = connection.execute(
            """
            SELECT dedupe_key, status, channel, attempts, last_error, sent_at
            FROM notification_deliveries
            WHERE kind = 'digest' AND workspace_id = ? AND dedupe_key LIKE ?
            """,
            (workspace_id, f"digest:{workspace_id}:{week_iso}:%"),
        ).fetchall()
    else:
        delivery_rows = connection.execute(
            """
            SELECT dedupe_key, status, channel, attempts, last_error, sent_at
            FROM notification_deliveries
            WHERE kind = 'digest' AND dedupe_key LIKE ?
            """,
            (f"digest:{week_iso}:%",),
        ).fetchall()
    deliveries_by_key = {row["dedupe_key"]: dict(row) for row in delivery_rows}

    def _dedupe_section_items(items: list[dict], text_key: str) -> list[dict]:
        seen: set[str] = set()
        result: list[dict] = []
        for entry in items:
            key_text = _clean_line(
                entry.get(text_key) or entry.get("description") or entry.get("decision") or entry.get("explanation")
            ).casefold()
            if key_text and key_text in seen:
                continue
            if key_text:
                seen.add(key_text)
            result.append(entry)
        return result

    for key, section in owner_map.items():
        for field_name, key_name in (
            ("decisions", "decision"),
            ("changed_commitments", "description"),
            ("unresolved_conflicts", "description"),
        ):
            section[field_name] = _dedupe_section_items(section[field_name], key_name)
        pid = section.get("person_id")
        if pid:
            section["slack_user_id"] = person_slack_ids.get(pid)
        dedupe_key = (
            f"digest:{workspace_id}:{week_iso}:{pid or key}"
            if workspace_id is not None
            else f"digest:{week_iso}:{pid or key}"
        )
        delivery = deliveries_by_key.get(dedupe_key)
        if delivery:
            section["delivery"] = {
                "status": delivery["status"],
                "channel": delivery["channel"],
                "attempts": delivery["attempts"],
                "last_error": delivery["last_error"],
                "sent_at": delivery["sent_at"],
            }

    return {
        "week_start": week_iso,
        "week_end": week_end.isoformat(),
        "timezone": workspace_timezone(),
        "owners": [
            owner_map[key]
            for key in sorted(
                owner_map,
                key=lambda k: (
                    # person: entries sort first (alphabetically by label)
                    0 if k.startswith("person:") else
                    # then "Not in roster"
                    1 if k == "__not_in_roster__" else
                    # then "Unassigned"
                    2,
                    owner_map[k]["owner"].casefold(),
                ),
            )
        ],
    }
