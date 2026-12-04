from contextlib import closing
from datetime import date
import sqlite3

from fastapi.testclient import TestClient

from app.db.database import SQLiteDatabase
from app.main import create_app
from app.tests.auth_helpers import authenticated_client
from app.schemas.analysis import ActionItemExtraction, DecisionExtraction, MeetingAnalysis
from app.services.decision_memory_service import index_analysis_decisions
from app.services.people_service import resolve_person_mapping
from app.services.task_service import insert_proposed_tasks


def test_exact_and_alias_mapping(tmp_path) -> None:
    db_path = tmp_path / "people_mapping.db"
    app = create_app(db_path)

    with authenticated_client(app) as client:
        # 1. Create a person
        res = client.post(
            "/api/people",
            json={
                "display_name": "Priya Sharma",
                "aliases": ["Priya", "PS"],
                "email": "priya@example.com",
                "timezone": "America/New_York",
            },
        )
        assert res.status_code == 201
        priya_id = res.json()["id"]

        # 2. Direct mapping resolution tests
        with closing(SQLiteDatabase(db_path).connect()) as conn:
            # Exact display name (case-insensitive)
            pid, status = resolve_person_mapping(conn, "priya sharma")
            assert pid == priya_id
            assert status == "mapped"

            # Alias match (case-insensitive)
            pid, status = resolve_person_mapping(conn, "priya")
            assert pid == priya_id
            assert status == "mapped"

            pid, status = resolve_person_mapping(conn, "PS")
            assert pid == priya_id
            assert status == "mapped"

        # 3. Create meeting and insert tasks
        meeting_res = client.post(
            "/api/meetings",
            json={
                "title": "Mapping Meeting",
                "meeting_date": "2026-11-25",
                "transcript": "Priya: Let's ship this.",
            },
        )
        meeting_id = meeting_res.json()["id"]

        analysis = MeetingAnalysis(
            summary="Test summary",
            decisions=[
                DecisionExtraction(
                    decision="Deploy v1",
                    evidence_text="Priya: Let's ship this.",
                    speaker_name="PS",
                    confidence="high",
                )
            ],
            action_items=[
                ActionItemExtraction(
                    description="Write docs",
                    evidence_text="Priya: Let's ship this.",
                    confidence="high",
                    owner="priya sharma",
                    speaker_name="Priya",
                    due_date=None,
                    due_date_text=None,
                ),
                ActionItemExtraction(
                    description="Review PR",
                    evidence_text="Priya: Let's ship this.",
                    confidence="high",
                    owner="PS",
                    speaker_name="PS",
                    due_date=None,
                    due_date_text=None,
                ),
            ],
        )

        with closing(SQLiteDatabase(db_path).connect()) as conn:
            with conn:
                insert_proposed_tasks(conn, meeting_id, analysis)
                index_analysis_decisions(conn, meeting_id, analysis)

        tasks_res = client.get(f"/api/meetings/{meeting_id}/tasks")
        assert tasks_res.status_code == 200
        tasks = tasks_res.json()
        assert len(tasks) == 2
        for t in tasks:
            assert t["owner_person_id"] == priya_id
            assert t["owner_roster_status"] == "mapped"
            assert t["speaker_person_id"] == priya_id
            assert t["speaker_roster_status"] == "mapped"

        decisions_res = client.get("/api/decisions")
        assert decisions_res.status_code == 200
        decisions = decisions_res.json()["items"]
        assert len(decisions) == 1
        assert decisions[0]["speaker_person_id"] == priya_id


def test_ambiguous_alias(tmp_path) -> None:
    db_path = tmp_path / "ambiguous.db"
    db = SQLiteDatabase(db_path)
    db.initialize()
    app = create_app(db_path)

    # Insert two people that share an alias directly into DB
    with closing(SQLiteDatabase(db_path).connect()) as conn:
        with conn:
            conn.execute(
                """
                INSERT INTO people (id, display_name, aliases, active, created_at, updated_at)
                VALUES ('p1', 'Alex Mercer', '["Al"]', 1, '2026-11-25T00:00:00', '2026-11-25T00:00:00')
                """
            )
            conn.execute(
                """
                INSERT INTO people (id, display_name, aliases, active, created_at, updated_at)
                VALUES ('p2', 'Albert Einstein', '["Al"]', 1, '2026-11-25T00:00:00', '2026-11-25T00:00:00')
                """
            )
            # Ambiguous alias mapping must return (None, 'ambiguous')
            pid, status = resolve_person_mapping(conn, "Al")
            assert pid is None
            assert status == "ambiguous"

    with authenticated_client(app) as client:
        # Create meeting and task with owner "Al"
        m = client.post(
            "/api/meetings",
            json={"title": "M", "transcript": "Text", "meeting_date": "2026-11-25"},
        ).json()
        analysis = MeetingAnalysis(
            summary="S",
            decisions=[],
            action_items=[
                ActionItemExtraction(
                    description="Ambiguous task",
                    evidence_text="Text",
                    confidence="high",
                    owner="Al",
                    due_date=None,
                    due_date_text=None,
                )
            ],
        )
        with closing(SQLiteDatabase(db_path).connect()) as conn:
            with conn:
                insert_proposed_tasks(conn, m["id"], analysis)

        tasks = client.get(f"/api/meetings/{m['id']}/tasks").json()
        assert tasks[0]["owner_person_id"] is None
        assert tasks[0]["owner_roster_status"] == "ambiguous"


def test_unmapped_owner(tmp_path) -> None:
    db_path = tmp_path / "unmapped.db"
    db = SQLiteDatabase(db_path)
    db.initialize()
    app = create_app(db_path)

    with closing(SQLiteDatabase(db_path).connect()) as conn:
        pid, status = resolve_person_mapping(conn, "Unknown Contributor")
        assert pid is None
        assert status == "unmapped"

    with authenticated_client(app) as client:
        m = client.post(
            "/api/meetings",
            json={"title": "M", "transcript": "Text", "meeting_date": "2026-11-25"},
        ).json()
        analysis = MeetingAnalysis(
            summary="S",
            decisions=[],
            action_items=[
                ActionItemExtraction(
                    description="Unmapped task",
                    evidence_text="Text",
                    confidence="high",
                    owner="Unknown Contributor",
                    due_date=None,
                    due_date_text=None,
                )
            ],
        )
        with closing(SQLiteDatabase(db_path).connect()) as conn:
            with conn:
                insert_proposed_tasks(conn, m["id"], analysis)

        tasks = client.get(f"/api/meetings/{m['id']}/tasks").json()
        assert tasks[0]["owner"] == "Unknown Contributor"
        assert tasks[0]["owner_person_id"] is None
        assert tasks[0]["owner_roster_status"] == "unmapped"


def test_deactivated_person_does_not_map(tmp_path) -> None:
    db_path = tmp_path / "deactivated.db"
    app = create_app(db_path)

    with authenticated_client(app) as client:
        # Create person
        p = client.post(
            "/api/people",
            json={"display_name": "Vikram Patel", "aliases": ["Vik"]},
        ).json()
        person_id = p["id"]

        # Deactivate
        deact = client.post(f"/api/people/{person_id}/deactivate")
        assert deact.status_code == 200
        assert deact.json()["active"] is False

        # Verify mapping no longer resolves to deactivated person
        with closing(SQLiteDatabase(db_path).connect()) as conn:
            pid, status = resolve_person_mapping(conn, "Vikram Patel")
            assert pid is None
            assert status == "unmapped"

            pid_alias, status_alias = resolve_person_mapping(conn, "Vik")
            assert pid_alias is None
            assert status_alias == "unmapped"

        # Verify reactivating works
        react = client.patch(f"/api/people/{person_id}", json={"active": True})
        assert react.status_code == 200
        assert react.json()["active"] is True

        with closing(SQLiteDatabase(db_path).connect()) as conn:
            pid, status = resolve_person_mapping(conn, "Vikram Patel")
            assert pid == person_id
            assert status == "mapped"


def test_person_validation_errors(tmp_path) -> None:
    db_path = tmp_path / "validation.db"
    app = create_app(db_path)

    with authenticated_client(app) as client:
        # Create initial person
        res = client.post(
            "/api/people",
            json={"display_name": "Alice Wang", "aliases": ["Ali"]},
        )
        assert res.status_code == 201

        # Duplicate display name (case-insensitive)
        dup_name = client.post(
            "/api/people",
            json={"display_name": "alice wang"},
        )
        assert dup_name.status_code == 400

        # Duplicate alias matching another display name
        alias_dup = client.post(
            "/api/people",
            json={"display_name": "Another Person", "aliases": ["Alice Wang"]},
        )
        assert alias_dup.status_code == 400

        # Duplicate alias matching another alias
        alias_dup2 = client.post(
            "/api/people",
            json={"display_name": "Another Person", "aliases": ["ali"]},
        )
        assert alias_dup2.status_code == 400

        # Display name equals own alias
        self_alias = client.post(
            "/api/people",
            json={"display_name": "Charlie", "aliases": ["charlie"]},
        )
        assert self_alias.status_code == 400

        # Empty display name
        empty_name = client.post(
            "/api/people",
            json={"display_name": "   "},
        )
        assert empty_name.status_code in (400, 422)

        # Invalid timezone
        invalid_tz = client.post(
            "/api/people",
            json={"display_name": "David", "timezone": "Mars/Phobos"},
        )
        assert invalid_tz.status_code in (400, 422)

        # Invalid email
        invalid_email = client.post(
            "/api/people",
            json={"display_name": "Eve", "email": "not-an-email"},
        )
        assert invalid_email.status_code in (400, 422)


def test_legacy_db_migration(tmp_path) -> None:
    db_path = tmp_path / "legacy.db"

    # 1. Create legacy schema without people table or new foreign keys
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute(
            """
            CREATE TABLE meetings (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                meeting_date TEXT,
                transcript TEXT NOT NULL,
                analysis_status TEXT NOT NULL DEFAULT 'not_started',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE decisions (
                id TEXT PRIMARY KEY,
                meeting_id TEXT NOT NULL,
                text TEXT NOT NULL,
                topic TEXT,
                project_id TEXT,
                source_quote TEXT NOT NULL,
                speaker_name TEXT,
                meeting_date TEXT,
                status TEXT NOT NULL DEFAULT 'active',
                superseded_by_decision_id TEXT,
                embedding BLOB,
                embedding_model TEXT,
                normalized_text TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE tasks (
                id TEXT PRIMARY KEY,
                meeting_id TEXT NOT NULL,
                source_item_key TEXT NOT NULL,
                description TEXT NOT NULL,
                speaker_name TEXT,
                speaker_attribution_status TEXT NOT NULL DEFAULT 'unknown',
                owner TEXT,
                due_date TEXT,
                due_date_text TEXT,
                deadline_text TEXT,
                deadline_certainty TEXT NOT NULL DEFAULT 'none',
                source_decision_id TEXT,
                evidence_text TEXT NOT NULL,
                confidence TEXT NOT NULL,
                approval_status TEXT NOT NULL DEFAULT 'proposed',
                task_status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        # Insert legacy task and decision
        conn.execute(
            """
            INSERT INTO tasks (
                id, meeting_id, source_item_key, description, owner, speaker_name,
                evidence_text, confidence, created_at, updated_at
            ) VALUES ('t1', 'm1', 'key1', 'Legacy task', 'Marcus Cole', 'Marcus Cole', 'quote', 'high', '2026-11-01', '2026-11-01')
            """
        )
        conn.execute(
            """
            INSERT INTO decisions (
                id, meeting_id, text, source_quote, speaker_name, normalized_text, created_at
            ) VALUES ('d1', 'm1', 'Legacy decision', 'quote', 'Marcus Cole', 'legacy decision', '2026-11-01')
            """
        )
        conn.commit()

    # 2. Run app creation (which calls database.initialize())
    app = create_app(db_path)
    with authenticated_client(app) as client:
        # Existing data still opens without error
        with closing(SQLiteDatabase(db_path).connect()) as conn:
            task = conn.execute("SELECT * FROM tasks WHERE id = 't1'").fetchone()
            assert task["owner"] == "Marcus Cole"
            assert "owner_person_id" in task.keys()
            assert task["owner_person_id"] is None

        # Add person matching Marcus Cole
        res = client.post("/api/people", json={"display_name": "Marcus Cole", "aliases": ["Marcus"]})
        assert res.status_code == 201
        marcus_id = res.json()["id"]

        # Verify task is automatically remapped
        with closing(SQLiteDatabase(db_path).connect()) as conn:
            task = conn.execute("SELECT * FROM tasks WHERE id = 't1'").fetchone()
            assert task["owner_person_id"] == marcus_id

            decision = conn.execute("SELECT * FROM decisions WHERE id = 'd1'").fetchone()
            assert decision["speaker_person_id"] == marcus_id


def test_roster_suggestions(tmp_path) -> None:
    db_path = tmp_path / "suggestions.db"
    app = create_app(db_path)

    with authenticated_client(app) as client:
        m = client.post(
            "/api/meetings",
            json={"title": "Meeting with unmapped folks", "transcript": "Some talk", "meeting_date": "2026-11-25"},
        ).json()
        analysis = MeetingAnalysis(
            summary="S",
            decisions=[
                DecisionExtraction(
                    decision="Decision 1",
                    evidence_text="Evidence",
                    speaker_name="Devin Chen",
                    confidence="high",
                )
            ],
            action_items=[
                ActionItemExtraction(
                    description="Action 1",
                    evidence_text="Evidence",
                    confidence="high",
                    owner="Mina Zhang",
                    speaker_name="Devin Chen",
                    due_date=None,
                    due_date_text=None,
                )
            ],
        )
        with closing(SQLiteDatabase(db_path).connect()) as conn:
            with conn:
                insert_proposed_tasks(conn, m["id"], analysis)
                index_analysis_decisions(conn, m["id"], analysis)

        suggestions = client.get("/api/people/suggestions").json()
        names = {s["name"] for s in suggestions}
        assert "Mina Zhang" in names
        assert "Devin Chen" in names

        # Add Mina Zhang to roster
        client.post("/api/people", json={"display_name": "Mina Zhang"})

        # After adding Mina, she should disappear from suggestions
        updated_suggestions = client.get("/api/people/suggestions").json()
        updated_names = {s["name"] for s in updated_suggestions}
        assert "Mina Zhang" not in updated_names
        assert "Devin Chen" in updated_names


def test_reactivate_person_conflict_and_future_reminders(tmp_path) -> None:
    from datetime import timedelta

    app = create_app(tmp_path / "people_reactivate.db")
    future_due = (date.today() + timedelta(days=5)).isoformat()

    with authenticated_client(app, role="admin", email="owner@meetflow.test") as client:
        person_res = client.post(
            "/api/people",
            json={
                "display_name": "Neha Kapoor",
                "aliases": ["Neha"],
                "timezone": "UTC",
            },
        )
        assert person_res.status_code == 201
        person_id = person_res.json()["id"]

        meeting = client.post(
            "/api/meetings",
            json={
                "title": "Planning",
                "meeting_date": date.today().isoformat(),
                "transcript": "Neha: I will ship the release checklist.",
            },
        ).json()

        with closing(app.state.database.connect()) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO tasks (
                        id, meeting_id, source_item_key, description, owner, owner_person_id,
                        due_date, deadline_certainty, evidence_text, confidence,
                        approval_status, task_status, external_provider, external_task_id,
                        external_sync_status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'explicit', ?, 'high', 'approved', 'pending', 'trello', 'card-existing-1', 'synced', ?, ?)
                    """,
                    (
                        "task-future-1",
                        meeting["id"],
                        "item-1",
                        "Ship release checklist",
                        "Neha Kapoor",
                        person_id,
                        future_due,
                        "Neha: I will ship the release checklist.",
                        "2026-01-01T00:00:00Z",
                        "2026-01-01T00:00:00Z",
                    ),
                )

        # Schedule initial reminders for future approved task
        from app.services.reminder_service import schedule_task_reminders

        with closing(app.state.database.connect()) as conn:
            with conn:
                schedule_task_reminders(conn, "task-future-1", date.fromisoformat(future_due))
            initial_reminders = conn.execute(
                "SELECT reminder_key, status FROM reminders WHERE task_id = 'task-future-1' ORDER BY reminder_key"
            ).fetchall()
            assert [r["reminder_key"] for r in initial_reminders] == [
                f"{future_due}:before_due",
                f"{future_due}:due_today",
            ]
            assert all(r["status"] == "pending" for r in initial_reminders)

        # Deactivate person -> pending reminders dismissed
        assert client.post(f"/api/people/{person_id}/deactivate").status_code == 200
        with closing(app.state.database.connect()) as conn:
            dismissed = conn.execute(
                "SELECT status FROM reminders WHERE task_id = 'task-future-1'"
            ).fetchall()
            assert all(r["status"] == "dismissed" for r in dismissed)

        # Create colliding active person (alias 'Neha') -> reactivate must return 409
        clash_res = client.post(
            "/api/people",
            json={"display_name": "Neha Alternate", "aliases": ["Neha"]},
        )
        assert clash_res.status_code == 201
        clash_id = clash_res.json()["id"]

        conflict_react = client.post(f"/api/people/{person_id}/reactivate")
        assert conflict_react.status_code == 409

        # Deactivate the colliding person -> reactivate succeeds, resumes reminders without duplicates,
        # and leaves synced Trello card / approved task untouched
        assert client.post(f"/api/people/{clash_id}/deactivate").status_code == 200
        ok_react = client.post(f"/api/people/{person_id}/reactivate")
        assert ok_react.status_code == 200
        assert ok_react.json()["active"] is True

        with closing(app.state.database.connect()) as conn:
            resumed = conn.execute(
                "SELECT reminder_key, status FROM reminders WHERE task_id = 'task-future-1' ORDER BY reminder_key"
            ).fetchall()
            assert len(resumed) == 2
            assert all(r["status"] == "pending" for r in resumed)
            task_row = conn.execute(
                "SELECT owner, owner_person_id, external_task_id, approval_status FROM tasks WHERE id = 'task-future-1'"
            ).fetchone()
            assert task_row["owner"] == "Neha Kapoor"
            assert task_row["owner_person_id"] == person_id
            assert task_row["external_task_id"] == "card-existing-1"
            assert task_row["approval_status"] == "approved"

        logs = client.get("/api/admin/audit-log").json()
        assert any(entry["action"] == "people.reactivated" for entry in logs)
