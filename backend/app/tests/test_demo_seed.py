import pytest
from fastapi.testclient import TestClient

from app.db.database import SQLiteDatabase
from app.main import create_app
from scripts.seed_demo import DEMO_PROJECT_ID, seed_demo_database


def test_demo_seed_is_idempotent_and_creates_expected_unresolved_conflict(tmp_path):
    database = SQLiteDatabase(tmp_path / "demo.db")

    first_conflicts = seed_demo_database(database.path)
    second_conflicts = seed_demo_database(database.path)

    with database.connect() as connection:
        meeting_count = connection.execute(
            "SELECT COUNT(*) FROM meetings WHERE project_id = ?",
            (DEMO_PROJECT_ID,),
        ).fetchone()[0]
        decision_count = connection.execute(
            """
            SELECT COUNT(*) FROM decisions d
            JOIN meetings m ON m.id = d.meeting_id
            WHERE m.project_id = ?
            """,
            (DEMO_PROJECT_ID,),
        ).fetchone()[0]
        finding = connection.execute(
            """
            SELECT f.classification, f.resolution_status, earlier.meeting_id
            FROM conflict_findings f
            JOIN decisions new ON new.id = f.new_decision_id
            JOIN decisions earlier ON earlier.id = f.earlier_decision_id
            WHERE new.meeting_id = 'demo-scope-m3'
            """
        ).fetchone()

    assert first_conflicts == second_conflicts == 1
    assert meeting_count == 3
    assert decision_count == 3
    assert finding["classification"] == "contradicts"
    assert finding["resolution_status"] == "unresolved"
    assert finding["meeting_id"] == "demo-scope-m1"


def test_demo_seed_refuses_non_demo_database_without_explicit_flag(tmp_path):
    database = SQLiteDatabase(tmp_path / "existing.db")
    database.initialize()
    with database.connect() as connection:
        connection.execute(
            """
            INSERT INTO meetings (
                id, title, transcript, analysis_status, created_at
            ) VALUES ('user-meeting', 'Existing user data', 'Transcript',
                      'not_started', '2026-11-20T10:00:00+00:00')
            """
        )
        connection.commit()

    with pytest.raises(RuntimeError, match="Refusing to seed"):
        seed_demo_database(database.path)

    first_conflicts = seed_demo_database(database.path, allow_existing=True)
    second_conflicts = seed_demo_database(database.path, allow_existing=True)
    with database.connect() as connection:
        meeting_count = connection.execute(
            "SELECT COUNT(*) FROM meetings"
        ).fetchone()[0]
        preserved = connection.execute(
            "SELECT title FROM meetings WHERE id = 'user-meeting'"
        ).fetchone()["title"]

    assert first_conflicts == second_conflicts == 1
    assert meeting_count == 4
    assert preserved == "Existing user data"


def test_demo_seed_is_opt_in_and_only_runs_for_empty_startup_database(
    tmp_path,
    monkeypatch,
):
    database_path = tmp_path / "spaces-demo.db"
    monkeypatch.delenv("DEMO_SEED", raising=False)

    with TestClient(create_app(database_path)) as client:
        assert client.get("/health").status_code == 200
    with SQLiteDatabase(database_path).connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM meetings").fetchone()[0] == 0

    monkeypatch.setenv("DEMO_SEED", "true")
    with TestClient(create_app(database_path)) as client:
        assert client.get("/health").status_code == 200
    with SQLiteDatabase(database_path).connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM meetings").fetchone()[0] == 3
        assert connection.execute(
            "SELECT COUNT(*) FROM workspaces WHERE name = 'Default workspace'"
        ).fetchone()[0] == 1


def test_demo_seed_does_not_modify_nonempty_startup_database(
    tmp_path,
    monkeypatch,
):
    database_path = tmp_path / "spaces-existing.db"
    database = SQLiteDatabase(database_path)
    database.initialize()
    with database.connect() as connection:
        connection.execute(
            """
            INSERT INTO meetings (
                id, title, transcript, analysis_status, created_at
            ) VALUES ('existing', 'Existing meeting', 'Transcript',
                      'not_started', '2026-12-09T00:00:00+00:00')
            """
        )
        connection.commit()

    monkeypatch.setenv("DEMO_SEED", "true")
    with TestClient(create_app(database_path)) as client:
        assert client.get("/health").status_code == 200
    with database.connect() as connection:
        rows = connection.execute(
            "SELECT id, title FROM meetings"
        ).fetchall()

    assert [(row["id"], row["title"]) for row in rows] == [
        ("existing", "Existing meeting")
    ]
