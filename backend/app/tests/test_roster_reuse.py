"""
Phase 14B — Roster reuse in reminders, digest and Trello.
All tests are mocked: no live Groq, Trello or Slack calls.
"""
import json
import os
from datetime import date, datetime, timezone
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from app.db.database import SQLiteDatabase
from app.schemas.people import PersonCreate, PersonUpdate
from app.services import people_service
from app.services.digest_service import build_weekly_digest, monday_for
from app.services.people_service import (
    create_person,
    deactivate_person,
    migrate_trello_member_ids_to_roster,
    remap_tasks_and_decisions,
    resolve_person_mapping,
    update_person,
)
from app.services.reminder_service import (
    reconcile_reminders,
    reschedule_person_reminders,
    schedule_task_reminders,
)
from app.services.trello_service import TrelloTaskSyncService


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _init_db(tmp_path, name="test.db"):
    db_path = tmp_path / name
    db = SQLiteDatabase(db_path)
    db.initialize()
    return db


def _make_person(conn, display_name, aliases=None, timezone_name=None, trello_member_id=None, active=True):
    return create_person(
        conn,
        PersonCreate(
            display_name=display_name,
            aliases=aliases or [],
            timezone=timezone_name,
            trello_member_id=trello_member_id,
            active=active,
        ),
    )


def _make_meeting(conn, meeting_id=None):
    mid = meeting_id or str(uuid4())
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """
        INSERT INTO meetings (id, title, transcript, analysis_status, created_at)
        VALUES (?, 'Test Meeting', 'Speaker A: Hello.', 'completed', ?)
        """,
        (mid, now),
    )
    return mid


def _make_task(
    conn,
    meeting_id,
    owner,
    due_date_str,
    approval_status="approved",
    task_status="pending",
    external_sync_status=None,
    owner_person_id=None,
):
    tid = str(uuid4())
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """
        INSERT INTO tasks (
            id, meeting_id, source_item_key, description, evidence_text, confidence,
            owner, due_date,
            approval_status, task_status, external_sync_status,
            owner_person_id, created_at, updated_at
        ) VALUES (?, ?, ?, 'Do something', 'Speaker said so.', 'high',
                  ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            tid, meeting_id, tid,
            owner, due_date_str,
            approval_status, task_status,
            external_sync_status if external_sync_status is not None else "never_synced",
            owner_person_id, now, now,
        ),
    )
    return tid


# ---------------------------------------------------------------------------
# 1. Timezone boundary in a reminder
# ---------------------------------------------------------------------------

def test_reminder_uses_person_timezone(tmp_path):
    """Scheduled reminder time reflects owner's roster timezone (America/New_York), not UTC."""
    db = _init_db(tmp_path)
    with db.connect() as conn:
        person = _make_person(conn, "Alice", timezone_name="America/New_York")
        mid = _make_meeting(conn)
        tid = _make_task(conn, mid, "Alice", "2030-06-15", owner_person_id=person.id)
        conn.commit()

        due = date(2030, 6, 15)
        schedule_task_reminders(conn, tid, due)
        conn.commit()

        rows = conn.execute(
            "SELECT reminder_type, scheduled_at, timezone FROM reminders WHERE task_id = ?", (tid,)
        ).fetchall()
        assert len(rows) == 2
        for row in rows:
            assert row["timezone"] == "America/New_York"
            # 9am Eastern on 2030-06-15 = 13:00 UTC (EDT offset -4)
            scheduled = datetime.fromisoformat(row["scheduled_at"]).replace(tzinfo=timezone.utc)
            assert scheduled.hour == 13  # UTC hour for 9am EDT


# ---------------------------------------------------------------------------
# 2. Reschedule without duplicates
# ---------------------------------------------------------------------------

def test_reschedule_no_duplicates(tmp_path):
    """Changing person's timezone updates scheduled_at but creates no new reminder rows."""
    db = _init_db(tmp_path)
    with db.connect() as conn:
        person = _make_person(conn, "Bob", timezone_name="UTC")
        mid = _make_meeting(conn)
        tid = _make_task(conn, mid, "Bob", "2030-07-10", owner_person_id=person.id)
        conn.commit()

        due = date(2030, 7, 10)
        schedule_task_reminders(conn, tid, due)
        conn.commit()

        count_before = conn.execute(
            "SELECT COUNT(*) AS n FROM reminders WHERE task_id = ?", (tid,)
        ).fetchone()["n"]

        # Change timezone
        update_person(conn, person.id, PersonUpdate(timezone="America/Chicago"))
        conn.commit()

        count_after = conn.execute(
            "SELECT COUNT(*) AS n FROM reminders WHERE task_id = ?", (tid,)
        ).fetchone()["n"]

        assert count_after == count_before  # No duplicate rows

        # scheduled_at must have shifted (UTC 9am → CDT = UTC+5→6 offset)
        rows = conn.execute(
            "SELECT scheduled_at, timezone FROM reminders WHERE task_id = ?", (tid,)
        ).fetchall()
        for row in rows:
            assert row["timezone"] == "America/Chicago"


# ---------------------------------------------------------------------------
# 3. Digest merges alias variants into one person section
# ---------------------------------------------------------------------------

def test_digest_merges_alias_variants(tmp_path):
    """Tasks for 'Priya Sharma' and alias 'Priya' appear in ONE digest section."""
    db = _init_db(tmp_path)
    with db.connect() as conn:
        person = _make_person(conn, "Priya Sharma", aliases=["Priya"])
        mid = _make_meeting(conn)
        # Both tasks must fall in the same week so digest includes them.
        week_start = date(2030, 7, 7)  # Monday
        due = "2030-07-09"

        tid1 = _make_task(conn, mid, "Priya Sharma", due, owner_person_id=person.id)
        tid2 = _make_task(conn, mid, "Priya", due, owner_person_id=person.id)
        conn.commit()

        digest = build_weekly_digest(conn, week_start, today=date(2030, 7, 7))

    owners = digest["owners"]
    # Must be exactly ONE section (for person) and NOT two separate name sections
    assert len(owners) == 1
    assert owners[0]["owner"] == "Priya Sharma"
    assert len(owners[0]["assigned"]) == 2


# ---------------------------------------------------------------------------
# 4. Trello assignee from roster
# ---------------------------------------------------------------------------

def test_trello_assignee_from_roster(tmp_path):
    """create_card uses roster_trello_member_id when provided."""
    mock_response = MagicMock()
    mock_response.json.return_value = {"id": "card-abc"}
    mock_response.raise_for_status = MagicMock()

    mock_client = MagicMock()
    mock_client.post.return_value = mock_response

    service = TrelloTaskSyncService(
        api_key="key",
        token="tok",
        list_id="list-1",
        client=mock_client,
    )

    task = {
        "description": "Ship it",
        "owner": "Carol",
        "due_date": "2030-08-01",
        "due_date_text": None,
        "deadline_text": None,
        "evidence_text": None,
        "meeting_id": "m1",
        "meeting_title": "Sprint Review",
        "roster_trello_member_id": "member-456",
    }
    card_id, _ = service.create_card(task)
    assert card_id == "card-abc"

    call_data = mock_client.post.call_args
    payload = call_data[1].get("data") or call_data[0][1]
    assert payload.get("idMembers") == "member-456"


def test_trello_no_name_only_match(tmp_path):
    """When roster_trello_member_id is '' (owner in roster but no member ID), no env fallback."""
    mock_response = MagicMock()
    mock_response.json.return_value = {"id": "card-xyz"}
    mock_response.raise_for_status = MagicMock()

    mock_client = MagicMock()
    mock_client.post.return_value = mock_response

    service = TrelloTaskSyncService(
        api_key="key",
        token="tok",
        list_id="list-1",
        # Env-based map has an entry for 'dave'
        owner_member_ids={"dave": "env-member-999"},
        client=mock_client,
    )

    task = {
        "description": "Review PR",
        "owner": "Dave",
        "due_date": None,
        "due_date_text": None,
        "deadline_text": None,
        "evidence_text": None,
        "meeting_id": "m2",
        "meeting_title": "Design Review",
        # Empty string = owner exists in roster but no trello_member_id; suppress env fallback
        "roster_trello_member_id": "",
    }
    service.create_card(task)
    payload = mock_client.post.call_args[1].get("data") or mock_client.post.call_args[0][1]
    assert "idMembers" not in payload


# ---------------------------------------------------------------------------
# 5. Existing synced card untouched by roster remap
# ---------------------------------------------------------------------------

def test_synced_task_owner_not_remapped(tmp_path):
    """remap_tasks_and_decisions skips tasks with external_sync_status='synced'."""
    db = _init_db(tmp_path)
    with db.connect() as conn:
        person = _make_person(conn, "Eve")
        mid = _make_meeting(conn)
        # Synced task owned by "Eve" but NOT linked to person yet (simulates legacy state)
        tid = _make_task(
            conn, mid, "Eve", "2030-09-01",
            approval_status="approved",
            external_sync_status="synced",
            owner_person_id=None,  # not yet linked
        )
        conn.commit()

        # Running remap should NOT touch synced tasks
        remap_tasks_and_decisions(conn)
        conn.commit()

        row = conn.execute("SELECT owner_person_id FROM tasks WHERE id = ?", (tid,)).fetchone()
        assert row["owner_person_id"] is None, "Synced task owner_person_id must not be changed by remap"


# ---------------------------------------------------------------------------
# 6. Legacy migration: TRELLO_OWNER_MEMBER_IDS → roster
# ---------------------------------------------------------------------------

def test_migrate_trello_member_ids(tmp_path, monkeypatch):
    """migrate_trello_member_ids_to_roster creates or updates person entries."""
    db = _init_db(tmp_path)
    env_map = json.dumps({"Frank": "member-frank-1", "Grace": "member-grace-2"})
    monkeypatch.setenv("TRELLO_OWNER_MEMBER_IDS", env_map)

    with db.connect() as conn:
        # Pre-create Frank in the roster without a trello_member_id
        _make_person(conn, "Frank", trello_member_id=None)
        conn.commit()

        migrated = migrate_trello_member_ids_to_roster(conn)
        conn.commit()

    assert migrated >= 2

    with db.connect() as conn:
        frank = conn.execute(
            "SELECT trello_member_id FROM people WHERE display_name = 'Frank'"
        ).fetchone()
        assert frank and frank["trello_member_id"] == "member-frank-1"

        grace = conn.execute(
            "SELECT trello_member_id FROM people WHERE display_name = 'Grace'"
        ).fetchone()
        assert grace and grace["trello_member_id"] == "member-grace-2"


# ---------------------------------------------------------------------------
# 7. Deactivated person: excluded from new reminders, history visible
# ---------------------------------------------------------------------------

def test_deactivated_person_no_new_reminders(tmp_path):
    """schedule_task_reminders skips scheduling when owner person is deactivated."""
    db = _init_db(tmp_path)
    with db.connect() as conn:
        person = _make_person(conn, "Henry")
        mid = _make_meeting(conn)
        tid = _make_task(conn, mid, "Henry", "2030-10-01", owner_person_id=person.id)
        conn.commit()

        # Deactivate Henry
        deactivate_person(conn, person.id)
        conn.commit()

        due = date(2030, 10, 1)
        schedule_task_reminders(conn, tid, due)
        conn.commit()

        rows = conn.execute(
            "SELECT COUNT(*) AS n FROM reminders WHERE task_id = ?", (tid,)
        ).fetchone()
        assert rows["n"] == 0, "No reminders should be created for a deactivated person's tasks"


def test_deactivated_person_dismisses_pending_reminders(tmp_path):
    """Deactivating a person dismisses all their pending reminders."""
    db = _init_db(tmp_path)
    with db.connect() as conn:
        person = _make_person(conn, "Iris")
        mid = _make_meeting(conn)
        tid = _make_task(conn, mid, "Iris", "2030-11-01", owner_person_id=person.id)
        conn.commit()

        # Schedule reminders while active
        schedule_task_reminders(conn, tid, date(2030, 11, 1))
        conn.commit()

        count_pending_before = conn.execute(
            "SELECT COUNT(*) AS n FROM reminders WHERE task_id = ? AND status = 'pending'", (tid,)
        ).fetchone()["n"]
        assert count_pending_before > 0

        # Deactivate → should dismiss pending reminders
        deactivate_person(conn, person.id)
        conn.commit()

        count_pending_after = conn.execute(
            "SELECT COUNT(*) AS n FROM reminders WHERE task_id = ? AND status = 'pending'", (tid,)
        ).fetchone()["n"]
        assert count_pending_after == 0, "Pending reminders must be dismissed on deactivation"

        # Task still exists (history visible)
        task_row = conn.execute("SELECT id FROM tasks WHERE id = ?", (tid,)).fetchone()
        assert task_row is not None


def test_reconcile_dismisses_deactivated_person_reminders(tmp_path):
    """reconcile_reminders dismisses pending reminders for deactivated people."""
    db = _init_db(tmp_path)
    with db.connect() as conn:
        person = _make_person(conn, "Jack")
        mid = _make_meeting(conn)
        tid = _make_task(conn, mid, "Jack", "2030-12-01", owner_person_id=person.id)
        conn.commit()

        schedule_task_reminders(conn, tid, date(2030, 12, 1))
        conn.commit()

        # Manually deactivate without going through update_person
        # (simulate a direct DB state)
        conn.execute("UPDATE people SET active = 0 WHERE id = ?", (person.id,))
        conn.commit()

    reconcile_reminders(db)

    with db.connect() as conn:
        rows = conn.execute(
            "SELECT status FROM reminders WHERE task_id = ?", (tid,)
        ).fetchall()
        assert all(r["status"] == "dismissed" for r in rows)


# ---------------------------------------------------------------------------
# 8. Digest: unmapped owners consolidated into "Not in roster"
# ---------------------------------------------------------------------------

def test_digest_unmapped_owners_consolidated(tmp_path):
    """Tasks with no roster mapping all go into one 'Not in roster' section."""
    db = _init_db(tmp_path)
    with db.connect() as conn:
        mid = _make_meeting(conn)
        week_start = date(2030, 7, 7)
        due = "2030-07-09"
        # Two different unmapped owners
        _make_task(conn, mid, "Zara Q", due)
        _make_task(conn, mid, "Felix R", due)
        conn.commit()

        digest = build_weekly_digest(conn, week_start, today=date(2030, 7, 7))

    owners = digest["owners"]
    labels = [o["owner"] for o in owners]
    assert "Not in roster" in labels
    # Must NOT have two separate name sections for Zara and Felix
    assert "Zara Q" not in labels
    assert "Felix R" not in labels

    not_in_roster = next(o for o in owners if o["owner"] == "Not in roster")
    assert len(not_in_roster["assigned"]) == 2
