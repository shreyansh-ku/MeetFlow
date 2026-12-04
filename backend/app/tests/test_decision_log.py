from fastapi.testclient import TestClient

from app.db.database import SQLiteDatabase
from app.main import create_app
from app.tests.auth_helpers import authenticated_client


def build_database(path):
    database = SQLiteDatabase(path)
    database.initialize()
    with database.connect() as connection:
        meetings = [
            ("m1", "Planning 1", "2026-11-02", "alpha"),
            ("m2", "Planning 2", "2026-11-09", "beta"),
            ("m3", "Planning 3", "2026-11-16", None),
        ]
        for meeting_id, title, meeting_date, project_id in meetings:
            connection.execute(
                """
                INSERT INTO meetings (
                    id, title, meeting_date, project_id, transcript,
                    analysis_status, created_at
                ) VALUES (?, ?, ?, ?, 'Transcript', 'not_started', ?)
                """,
                (
                    meeting_id,
                    title,
                    meeting_date,
                    project_id,
                    f"{meeting_date}T10:00:00+00:00",
                ),
            )
        decisions = [
            (
                "new-feature",
                "m2",
                "Add an export feature",
                "Mina: Add the export feature before launch.",
                "Mina",
                "excepted",
                None,
                "add an export feature",
            ),
            (
                "old-scope",
                "m1",
                "Freeze the feature scope",
                "Mina: No new features before launch.",
                "Mina",
                "superseded",
                "new-feature",
                "freeze the feature scope",
            ),
            (
                "support-rotation",
                "m3",
                "Rotate the support schedule",
                "Jon: Move support rotation to Thursdays.",
                "Jon",
                "rejected",
                None,
                "rotate the support schedule",
            ),
        ]
        for decision_id, meeting_id, text, quote, speaker, status, replaces, normalized in decisions:
            connection.execute(
                """
                INSERT INTO decisions (
                    id, meeting_id, text, topic, project_id, source_quote,
                    speaker_name, meeting_date, status, superseded_by_decision_id,
                    normalized_text, created_at
                )
                SELECT ?, m.id, ?, NULL, m.project_id, ?, ?, m.meeting_date,
                       ?, ?, ?, m.created_at
                FROM meetings m WHERE m.id = ?
                """,
                (
                    decision_id,
                    text,
                    quote,
                    speaker,
                    status,
                    replaces,
                    normalized,
                    meeting_id,
                ),
            )
        connection.commit()
    return database


def test_decision_log_search_project_status_and_meeting_filters(tmp_path):
    app = create_app(tmp_path / "decision-filters.db")
    build_database(app.state.database.path)

    with authenticated_client(app) as client:
        search = client.get(
            "/api/decisions",
            params={"search": "feature", "project_id": "alpha"},
        )
        rejected = client.get(
            "/api/decisions",
            params={
                "search": "support",
                "unscoped": "true",
                "status": "rejected",
                "meeting_id": "m3",
            },
        )
        no_project_match = client.get(
            "/api/decisions",
            params={"search": "feature", "project_id": "gamma"},
        )
        beta_match = client.get(
            "/api/decisions",
            params={"search": "feature", "project_id": "beta"},
        )

    assert search.status_code == 200
    assert [item["id"] for item in search.json()["items"]] == ["old-scope"]
    assert rejected.status_code == 200
    assert [item["id"] for item in rejected.json()["items"]] == ["support-rotation"]
    assert no_project_match.json()["items"] == []
    assert [item["id"] for item in beta_match.json()["items"]] == ["new-feature"]


def test_superseded_decision_links_to_replacement_text_and_date(tmp_path):
    app = create_app(tmp_path / "decision-replacement.db")
    build_database(app.state.database.path)

    with authenticated_client(app) as client:
        response = client.get(
            "/api/decisions",
            params={"decision_id": "old-scope"},
        )

    item = response.json()["items"][0]
    assert item["status"] == "superseded"
    assert item["superseded_by_decision_id"] == "new-feature"
    assert item["superseded_by_decision_text"] == "Add an export feature"
    assert item["superseded_by_date"] == "2026-11-09"
    assert item["meeting_id"] == "m1"


def test_decision_log_pagination_returns_stable_newest_first_pages(tmp_path):
    app = create_app(tmp_path / "decision-pagination.db")
    build_database(app.state.database.path)

    with authenticated_client(app) as client:
        first = client.get("/api/decisions", params={"page": 1, "page_size": 2})
        second = client.get("/api/decisions", params={"page": 2, "page_size": 2})
        invalid_page_size = client.get(
            "/api/decisions",
            params={"page": 1, "page_size": 101},
        )

    assert first.status_code == 200
    assert first.json()["total"] == 3
    assert first.json()["pages"] == 2
    assert [item["meeting_id"] for item in first.json()["items"]] == ["m3", "m2"]
    assert [item["meeting_id"] for item in second.json()["items"]] == ["m1"]
    assert invalid_page_size.status_code == 422
