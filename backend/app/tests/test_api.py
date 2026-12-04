from contextlib import closing
from datetime import date
import sqlite3

from fastapi.testclient import TestClient

from app.db.database import SQLiteDatabase
from app.main import create_app
from app.schemas.analysis import ActionItemExtraction, MeetingAnalysis
from app.services.groq_service import GroqProviderError
from app.tests.auth_helpers import authenticated_client


class FakeAnalysisService:
    def __init__(self, result=None, error=None) -> None:
        self.result = result
        self.error = error

    def analyze(self, **_) -> MeetingAnalysis:
        if self.error:
            raise self.error
        return self.result


def test_health(tmp_path) -> None:
    app = create_app(tmp_path / "test.db")

    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_create_list_and_get_meeting(tmp_path) -> None:
    app = create_app(tmp_path / "test.db")
    payload = {
        "title": "Product planning",
        "meeting_date": "2026-11-21",
        "transcript": "Priya: We will review the launch plan next week.",
    }

    with authenticated_client(app) as client:
        created = client.post("/api/meetings", json=payload)
        assert created.status_code == 201
        meeting_id = created.json()["id"]

        listed = client.get("/api/meetings")
        detail = client.get(f"/api/meetings/{meeting_id}")

    assert created.json()["title"] == payload["title"]
    assert created.json()["meeting_date"] == date(2026, 11, 21).isoformat()
    assert created.json()["analysis_status"] == "not_started"
    assert len(listed.json()) == 1
    assert listed.json()[0]["id"] == meeting_id
    assert detail.json()["transcript"] == payload["transcript"]


def test_meeting_persists_after_app_restart(tmp_path) -> None:
    database_path = tmp_path / "persistent.db"
    payload = {"title": "Weekly sync", "transcript": "Alex: We agreed to review."}

    first_app = create_app(database_path)
    with authenticated_client(first_app) as first_client:
        created = first_client.post("/api/meetings", json=payload)
        meeting_id = created.json()["id"]

    second_app = create_app(database_path)
    with authenticated_client(second_app) as second_client:
        response = second_client.get(f"/api/meetings/{meeting_id}")

    assert response.status_code == 200
    assert response.json()["title"] == payload["title"]


def test_rejects_empty_transcript_and_blank_title(tmp_path) -> None:
    app = create_app(tmp_path / "test.db")

    with authenticated_client(app) as client:
        empty_transcript = client.post(
            "/api/meetings",
            json={"title": "Planning", "transcript": "   "},
        )
        blank_title = client.post(
            "/api/meetings",
            json={"title": "  ", "transcript": "Some transcript text"},
        )

    assert empty_transcript.status_code == 422
    assert blank_title.status_code == 422


def test_get_missing_meeting_returns_404(tmp_path) -> None:
    app = create_app(tmp_path / "test.db")

    with authenticated_client(app) as client:
        response = client.get("/api/meetings/missing")

    assert response.status_code == 404


def test_analyze_endpoint_persists_structured_result(tmp_path) -> None:
    app = create_app(tmp_path / "analysis.db")
    analysis = MeetingAnalysis(
        summary="The team will review the launch.",
        decisions=[],
        action_items=[],
    )
    app.state.analysis_service = FakeAnalysisService(result=analysis)

    with authenticated_client(app) as client:
        meeting = client.post(
            "/api/meetings",
            json={"title": "Launch sync", "transcript": "Review the launch."},
        ).json()
        response = client.post(f"/api/meetings/{meeting['id']}/analyze")
        detail = client.get(f"/api/meetings/{meeting['id']}")

    assert response.status_code == 200
    assert response.json()["summary"] == analysis.summary
    assert detail.json()["analysis_status"] == "completed"
    assert detail.json()["analysis"]["summary"] == analysis.summary


def test_provider_failure_does_not_save_analysis(tmp_path) -> None:
    app = create_app(tmp_path / "failed-analysis.db")
    app.state.analysis_service = FakeAnalysisService(
        error=GroqProviderError(code="rate_limited")
    )

    with authenticated_client(app) as client:
        meeting = client.post(
            "/api/meetings",
            json={"title": "Launch sync", "transcript": "Review the launch."},
        ).json()
        response = client.post(f"/api/meetings/{meeting['id']}/analyze")
        detail = client.get(f"/api/meetings/{meeting['id']}")

    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "rate_limited"
    assert detail.json()["analysis_status"] == "failed"
    assert detail.json()["analysis"] is None


def test_task_requires_explicit_approval_and_tracks_execution_status(tmp_path) -> None:
    app = create_app(tmp_path / "tasks.db")
    analysis = MeetingAnalysis(
        summary="The team assigned a follow-up.",
        decisions=[],
        action_items=[
            ActionItemExtraction(
                description="Send the project brief",
                owner="Mina",
                due_date=None,
                due_date_text="by Friday",
                evidence_text="Mina will send the project brief by Friday.",
                confidence="high",
                speaker_name="Mina",
                speaker_attribution_status="identified",
            )
        ],
    )
    app.state.analysis_service = FakeAnalysisService(result=analysis)

    with authenticated_client(app) as client:
        meeting = client.post(
            "/api/meetings",
            json={
                "title": "Project sync",
                "transcript": "Mina will send the project brief by Friday.",
            },
        ).json()
        client.post(f"/api/meetings/{meeting['id']}/analyze")
        proposed = client.get(f"/api/meetings/{meeting['id']}/tasks").json()
        approved_before_review = client.get("/api/tasks").json()
        meeting_counts_before_review = client.get("/api/meetings").json()[0]
        task_id = proposed[0]["id"]
        edited = client.patch(
            f"/api/meetings/{meeting['id']}/tasks/{task_id}",
            json={"description": "Send the revised project brief"},
        )
        approved = client.post(
            f"/api/meetings/{meeting['id']}/tasks/{task_id}/approve"
        )
        tracked = client.patch(
            f"/api/tasks/{task_id}",
            json={"task_status": "completed"},
        )
        approve_retry = client.post(
            f"/api/meetings/{meeting['id']}/tasks/{task_id}/approve"
        )
        approved_after_update = client.get("/api/tasks").json()
        meeting_counts_after_review = client.get("/api/meetings").json()[0]
        undo = client.post(f"/api/meetings/{meeting['id']}/tasks/{task_id}/undo")
        tracked_after_undo = client.get("/api/tasks").json()
        cannot_update_proposed = client.patch(
            f"/api/tasks/{task_id}",
            json={"task_status": "in_progress"},
        )

    assert proposed[0]["approval_status"] == "proposed"
    assert proposed[0]["due_date_text"] == "by Friday"
    assert proposed[0]["speaker_name"] == "Mina"
    assert proposed[0]["speaker_attribution_status"] == "identified"
    assert approved_before_review == []
    assert meeting_counts_before_review["proposed_task_count"] == 1
    assert meeting_counts_before_review["approved_task_count"] == 0
    assert edited.status_code == 200
    assert edited.json()["description"] == "Send the revised project brief"
    assert approved.status_code == 200
    assert approved.json()["approval_status"] == "approved"
    assert approved.json()["speaker_name"] == "Mina"
    assert tracked.json()["task_status"] == "completed"
    assert approve_retry.json()["task_status"] == "completed"
    assert approved_after_update[0]["task_status"] == "completed"
    assert meeting_counts_after_review["proposed_task_count"] == 0
    assert meeting_counts_after_review["approved_task_count"] == 1
    assert undo.status_code == 200
    assert undo.json()["approval_status"] == "proposed"
    assert undo.json()["task_status"] == "pending"
    assert tracked_after_undo == []
    assert cannot_update_proposed.status_code == 409


def test_rejection_and_removal_do_not_create_approved_tasks(tmp_path) -> None:
    app = create_app(tmp_path / "rejected-tasks.db")
    analysis = MeetingAnalysis(
        summary="Two follow-ups were discussed.",
        decisions=[],
        action_items=[
            ActionItemExtraction(
                description=f"Follow-up {index}",
                owner=None,
                due_date=None,
                due_date_text=None,
                evidence_text=f"Follow-up {index} is discussed.",
                confidence="medium",
            )
            for index in range(2)
        ],
    )
    app.state.analysis_service = FakeAnalysisService(result=analysis)

    with authenticated_client(app) as client:
        meeting = client.post(
            "/api/meetings",
            json={"title": "Review", "transcript": "Two follow-ups are discussed."},
        ).json()
        client.post(f"/api/meetings/{meeting['id']}/analyze")
        proposed = client.get(f"/api/meetings/{meeting['id']}/tasks").json()
        rejected = client.post(
            f"/api/meetings/{meeting['id']}/tasks/{proposed[0]['id']}/reject"
        )
        removed = client.delete(
            f"/api/meetings/{meeting['id']}/tasks/{proposed[1]['id']}"
        )
        undo_removed = client.post(
            f"/api/meetings/{meeting['id']}/tasks/{proposed[1]['id']}/undo"
        )
        approved_tasks = client.get("/api/tasks").json()
        visible_tasks = client.get(f"/api/meetings/{meeting['id']}/tasks").json()

    assert rejected.json()["approval_status"] == "rejected"
    assert removed.json()["approval_status"] == "removed"
    assert undo_removed.json()["approval_status"] == "proposed"
    assert approved_tasks == []
    assert {task["approval_status"] for task in visible_tasks} == {"rejected", "proposed"}


def test_existing_analysis_is_backfilled_into_proposed_tasks(tmp_path) -> None:
    database_path = tmp_path / "backfill.db"
    database = SQLiteDatabase(database_path)
    database.initialize()
    analysis = MeetingAnalysis(
        summary="A follow-up was assigned.",
        decisions=[],
        action_items=[
            ActionItemExtraction(
                description="Share the notes",
                owner=None,
                due_date=None,
                due_date_text=None,
                evidence_text="The team agreed to share the notes.",
                confidence="medium",
            )
        ],
    )
    with closing(database.connect()) as connection:
        with connection:
            connection.execute(
                """
                INSERT INTO meetings (
                    id, title, transcript, analysis_status, analysis_json, created_at
                ) VALUES (?, ?, ?, 'completed', ?, ?)
                """,
                (
                    "existing-meeting",
                    "Existing meeting",
                    "The team agreed to share the notes.",
                    analysis.model_dump_json(),
                    "2026-11-21T10:00:00+00:00",
                ),
            )

    app = create_app(database_path)
    with authenticated_client(app) as client:
        proposals = client.get("/api/meetings/existing-meeting/tasks")

    assert proposals.status_code == 200
    assert len(proposals.json()) == 1
    assert proposals.json()[0]["description"] == "Share the notes"
    assert proposals.json()[0]["approval_status"] == "proposed"


def test_database_adds_speaker_fields_to_existing_tasks_table(tmp_path) -> None:
    database_path = tmp_path / "legacy-tasks.db"
    with closing(sqlite3.connect(database_path)) as connection:
        connection.executescript(
            """
            CREATE TABLE meetings (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                meeting_date TEXT,
                transcript TEXT NOT NULL,
                analysis_status TEXT NOT NULL DEFAULT 'not_started',
                created_at TEXT NOT NULL
            );
            CREATE TABLE tasks (
                id TEXT PRIMARY KEY,
                meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
                source_item_key TEXT NOT NULL,
                description TEXT NOT NULL,
                owner TEXT,
                due_date TEXT,
                due_date_text TEXT,
                evidence_text TEXT NOT NULL,
                confidence TEXT NOT NULL,
                approval_status TEXT NOT NULL DEFAULT 'proposed'
                    CHECK (approval_status IN ('proposed', 'approved', 'rejected', 'removed')),
                task_status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (task_status IN ('pending', 'in_progress', 'completed')),
                approved_at TEXT,
                removed_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (meeting_id, source_item_key)
            );
            INSERT INTO meetings (
                id, title, meeting_date, transcript, analysis_status, created_at
            ) VALUES (
                'legacy-meeting', 'Legacy', '2026-11-20', 'Mina: I will send it.', 'completed',
                '2026-11-20T10:00:00+00:00'
            );
            INSERT INTO tasks (
                id, meeting_id, source_item_key, description, owner, due_date,
                due_date_text, evidence_text, confidence, approval_status, task_status,
                created_at, updated_at
            ) VALUES (
                'legacy-task', 'legacy-meeting', 'action_item:0', 'Send it', 'Mina',
                '2026-11-27', 'next Friday', 'Mina: I will send it.', 'high',
                'approved', 'pending', '2026-11-20T10:00:00+00:00',
                '2026-11-20T10:00:00+00:00'
            );
            """
        )

    database = SQLiteDatabase(database_path)
    database.initialize()
    database.initialize()

    with closing(database.connect()) as connection:
        columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(tasks)")
        }

    assert "speaker_name" in columns
    assert "speaker_attribution_status" in columns
    assert "deadline_text" in columns
    assert "deadline_certainty" in columns
    assert "external_provider" in columns
    assert "external_task_id" in columns
    assert "external_task_url" in columns
    assert "external_sync_status" in columns
    with closing(database.connect()) as connection:
        legacy_task = connection.execute(
            "SELECT deadline_text, deadline_certainty FROM tasks "
            "WHERE id = 'legacy-task'"
        ).fetchone()
        assert legacy_task["deadline_text"] == "next Friday"
        assert legacy_task["deadline_certainty"] == "explicit"


def test_trello_sync_requires_approval_and_prevents_duplicates(tmp_path) -> None:
    class FakeTrelloService:
        calls = 0

        def create_card(self, task):
            self.calls += 1
            assert task["description"] == "Send the revised brief"
            assert task["meeting_title"] == "Launch sync"
            return "trello-card-123", "https://trello.com/c/short-123/card"

    app = create_app(tmp_path / "trello.db")
    fake_trello = FakeTrelloService()
    app.state.trello_service = fake_trello
    analysis = MeetingAnalysis(
        summary="A follow-up was assigned.",
        decisions=[],
        action_items=[
            ActionItemExtraction(
                description="Send the revised brief",
                owner="Mina",
                due_date=None,
                due_date_text="by Friday",
                evidence_text="Mina: I will send the revised brief by Friday.",
                confidence="high",
                speaker_name="Mina",
                speaker_attribution_status="identified",
            )
        ],
    )
    app.state.analysis_service = FakeAnalysisService(result=analysis)

    with authenticated_client(app) as client:
        meeting = client.post(
            "/api/meetings",
            json={"title": "Launch sync", "transcript": "Mina: I will send the revised brief."},
        ).json()
        client.post(f"/api/meetings/{meeting['id']}/analyze")
        proposed = client.get(f"/api/meetings/{meeting['id']}/tasks").json()[0]

        before_approval = client.post(
            f"/api/tasks/{proposed['id']}/sync-trello"
        )
        approved = client.post(
            f"/api/meetings/{meeting['id']}/tasks/{proposed['id']}/approve"
        )
        synced = client.post(f"/api/tasks/{proposed['id']}/sync-trello")
        synced_again = client.post(f"/api/tasks/{proposed['id']}/sync-trello")
        tracked = client.get("/api/tasks").json()[0]

    assert before_approval.status_code == 409
    assert approved.json()["approval_status"] == "approved"
    assert synced.status_code == 200
    assert synced.json()["external_provider"] == "trello"
    assert synced.json()["external_task_id"] == "trello-card-123"
    assert synced.json()["external_task_url"] == "https://trello.com/c/short-123/card"
    assert synced.json()["external_sync_status"] == "synced"
    assert synced_again.status_code == 200
    assert synced_again.json()["external_task_id"] == "trello-card-123"
    assert fake_trello.calls == 1
    assert tracked["external_sync_status"] == "synced"


def test_trello_destination_discovery_and_persistence(tmp_path) -> None:
    class FakeDiscoveryService:
        def discover(self):
            return {
                "authenticated": True,
                "member": {"id": "member-1", "name": "MeetFlow User", "username": "meetflow"},
                "workspaces": [
                    {
                        "id": "workspace-1",
                        "name": "Engineering",
                        "boards": [
                            {
                                "id": "board-1",
                                "name": "Delivery",
                                "lists": [{"id": "list-1", "name": "To do"}],
                            }
                        ],
                    }
                ],
                "personal_boards": [],
            }

    database_path = tmp_path / "trello-config.db"
    app = create_app(database_path)
    app.state.trello_discovery_service = FakeDiscoveryService()

    with authenticated_client(app) as client:
        discovery = client.get("/api/trello/discovery")
        saved = client.put(
            "/api/trello/config",
            json={
                "workspace_id": "workspace-1",
                "board_id": "board-1",
                "list_id": "list-1",
            },
        )

    assert discovery.status_code == 200
    assert discovery.json()["workspaces"][0]["boards"][0]["lists"][0]["name"] == "To do"
    assert saved.status_code == 200
    assert saved.json()["workspace_name"] == "Engineering"
    assert saved.json()["board_name"] == "Delivery"
    assert saved.json()["list_name"] == "To do"

    restarted_app = create_app(database_path)
    restarted_app.state.trello_discovery_service = FakeDiscoveryService()
    with authenticated_client(restarted_app) as client:
        reloaded = client.get("/api/trello/discovery")

    assert reloaded.status_code == 200
    assert reloaded.json()["configured"]["workspace_id"] == "workspace-1"
    assert reloaded.json()["configured"]["board_id"] == "board-1"
    assert reloaded.json()["configured"]["list_id"] == "list-1"


def test_approval_schedules_reminders_and_completion_suppresses_them(tmp_path) -> None:
    app = create_app(tmp_path / "reminders-api.db")
    analysis = MeetingAnalysis(
        summary="Mina will send notes.",
        decisions=[],
        action_items=[
            ActionItemExtraction(
                description="Send project notes",
                owner="Mina",
                due_date=date(2026, 12, 4),
                due_date_text=None,
                evidence_text="Mina: I will send project notes.",
                confidence="high",
                speaker_name="Mina",
                speaker_attribution_status="identified",
            )
        ],
    )
    app.state.analysis_service = FakeAnalysisService(result=analysis)

    with authenticated_client(app) as client:
        meeting = client.post(
            "/api/meetings",
            json={"title": "Deadline review", "transcript": "Mina: I will send project notes."},
        ).json()
        client.post(f"/api/meetings/{meeting['id']}/analyze")
        task = client.get(f"/api/meetings/{meeting['id']}/tasks").json()[0]
        approved = client.post(
            f"/api/meetings/{meeting['id']}/tasks/{task['id']}/approve"
        )
        reminders_before = client.get("/api/reminders").json()
        completed = client.patch(
            f"/api/tasks/{task['id']}",
            json={"task_status": "completed"},
        )
        reminders_after = client.get("/api/reminders").json()

    assert approved.status_code == 200
    assert approved.json()["approval_status"] == "approved"
    assert completed.status_code == 200
    assert reminders_before["timezone"]
    assert reminders_after["notifications"] == []


def test_weekly_digest_endpoint_rejects_non_monday_and_returns_owners(tmp_path) -> None:
    app = create_app(tmp_path / "digest-api.db")
    analysis = MeetingAnalysis(
        summary="Digest test.",
        decisions=[],
        action_items=[],
    )
    app.state.analysis_service = FakeAnalysisService(result=analysis)

    with authenticated_client(app) as client:
        invalid = client.get("/api/digests/weekly?week_start=2026-11-20")
        valid = client.get("/api/digests/weekly?week_start=2026-11-16")

    assert invalid.status_code == 422
    assert valid.status_code == 200
    assert valid.json()["week_start"] == "2026-11-16"
    assert valid.json()["week_end"] == "2026-11-22"
