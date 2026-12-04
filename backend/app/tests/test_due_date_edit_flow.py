"""
End-to-end test verifying due_date='2026-12-02' persists cleanly through
proposal edit -> approval -> digest -> reminders -> Trello sync.
"""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.db.database import SQLiteDatabase
from app.main import create_app
from app.services.trello_service import TrelloTaskSyncService
from app.tests.auth_helpers import authenticated_client


def test_edit_due_date_2026_12_02_persists_across_digest_reminders_and_trello(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "due-date-flow.db"
    db = SQLiteDatabase(db_path)
    db.initialize()

    with closing(db.connect()) as conn:
        with conn:
            now = datetime.now(timezone.utc).isoformat()
            conn.execute(
                """
                INSERT INTO meetings (id, title, meeting_date, transcript, analysis_status, created_at)
                VALUES ('m-dec', 'December Planning', '2026-11-27', 'Asha: Ship docs soon.', 'completed', ?)
                """,
                (now,),
            )
            conn.execute(
                """
                INSERT INTO tasks (
                    id, meeting_id, source_item_key, description, owner,
                    due_date, due_date_text, deadline_text, deadline_certainty,
                    evidence_text, confidence, approval_status, task_status,
                    created_at, updated_at
                ) VALUES (
                    't-dec', 'm-dec', 'action_item:0', 'Ship docs', 'Asha',
                    NULL, 'soon', 'soon', 'ambiguous',
                    'Asha: Ship docs soon.', 'high', 'proposed', 'pending',
                    ?, ?
                )
                """,
                (now, now),
            )

    mock_response = MagicMock()
    mock_response.json.return_value = {"id": "card-dec-2"}
    mock_response.raise_for_status = MagicMock()
    mock_http = MagicMock()
    mock_http.post.return_value = mock_response

    app = create_app(db_path)
    app.state.trello_service = TrelloTaskSyncService(
        api_key="k", token="t", list_id="l", client=mock_http
    )

    with authenticated_client(app) as client:
        # 1. Edit proposal with ISO 2026-12-02
        edited = client.patch(
            "/api/meetings/m-dec/tasks/t-dec",
            json={"due_date": "2026-12-02", "due_date_text": "02-12-2026"},
        )
        assert edited.status_code == 200
        assert edited.json()["due_date"] == "2026-12-02"
        assert edited.json()["deadline_certainty"] == "explicit"

        # 2. Approve task
        approved = client.post("/api/meetings/m-dec/tasks/t-dec/approve")
        assert approved.status_code == 200
        assert approved.json()["due_date"] == "2026-12-02"

        # 3. Digest uses 2026-12-02 (week of Monday 2026-11-30)
        digest = client.get("/api/digests/weekly?week_start=2026-11-30")
        assert digest.status_code == 200
        all_assigned = [
            item
            for owner in digest.json()["owners"]
            for item in owner["assigned"]
        ]
        assert any(
            item["id"] == "t-dec" and item["due_date"] == "2026-12-02"
            for item in all_assigned
        )

        # 4. Trello sync sends 2026-12-02T23:59:59Z
        synced = client.post("/api/tasks/t-dec/sync-trello")
        assert synced.status_code == 200
        payload = mock_http.post.call_args[1]["data"]
        assert payload["due"] == "2026-12-02T23:59:59Z"

    # 5. Reminders table has 2026-12-02 keys
    with closing(db.connect()) as conn:
        keys = {
            row["reminder_key"]
            for row in conn.execute(
                "SELECT reminder_key FROM reminders WHERE task_id = 't-dec'"
            ).fetchall()
        }
    assert keys == {"2026-12-02:before_due", "2026-12-02:due_today"}
