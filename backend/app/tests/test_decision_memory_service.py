import sqlite3
from contextlib import closing

import numpy as np
from fastapi.testclient import TestClient

from app.db.database import SQLiteDatabase
from app.main import create_app
from app.tests.auth_helpers import authenticated_client
from app.schemas.analysis import DecisionExtraction, MeetingAnalysis
from app.services.decision_memory_service import (
    backfill_decisions,
    index_analysis_decisions,
    retrieve_related_decisions,
)


class FakeEmbedder:
    def encode(self, texts: list[str]) -> list[bytes]:
        vectors = []
        for text in texts:
            normalized = text.casefold()
            if "freeze scope" in normalized or "no new features" in normalized:
                vector = [1.0, 0.0]
            elif "pricing" in normalized:
                vector = [0.0, 1.0]
            elif "feature scope" in normalized:
                vector = [0.8, 0.6]
            else:
                vector = [0.0, 0.0]
            vectors.append(np.asarray(vector, dtype=np.float32).tobytes())
        return vectors


class RaisingEmbedder:
    def encode(self, texts: list[str]) -> list[bytes]:
        raise RuntimeError("Embedding model unavailable")


def create_database(path, meetings):
    database = SQLiteDatabase(path)
    database.initialize()
    with database.connect() as connection:
        for meeting_id, meeting_date, project_id, created_at in meetings:
            connection.execute(
                """
                INSERT INTO meetings (
                    id, title, meeting_date, project_id, transcript,
                    analysis_status, created_at
                ) VALUES (?, ?, ?, ?, 'Source transcript', 'completed', ?)
                """,
                (meeting_id, meeting_id, meeting_date, project_id, created_at),
            )
    return database


def add_decision(
    database,
    meeting_id,
    text,
    quote=None,
    status="active",
    embedder=None,
):
    analysis = MeetingAnalysis(
        summary="Decision summary.",
        decisions=[
            DecisionExtraction(
                decision=text,
                evidence_text=quote or text,
                confidence="high",
                speaker_name="Mina",
                speaker_attribution_status="identified",
            )
        ],
        action_items=[],
    )
    with database.connect() as connection:
        index_analysis_decisions(connection, meeting_id, analysis, embedder)
        if status != "active":
            connection.execute(
                "UPDATE decisions SET status = ? WHERE meeting_id = ?",
                (status, meeting_id),
            )
    with database.connect() as connection:
        return connection.execute(
            "SELECT id FROM decisions WHERE meeting_id = ?",
            (meeting_id,),
        ).fetchone()["id"]


def add_meeting(database, meeting_id, analysis, project_id=None):
    with database.connect() as connection:
        connection.execute(
            """
            INSERT INTO meetings (
                id, title, meeting_date, project_id, transcript,
                analysis_status, analysis_json, created_at
            ) VALUES (?, ?, '2026-11-22', ?, 'Source transcript', 'completed', ?, ?)
            """,
            (
                meeting_id,
                meeting_id,
                project_id,
                analysis.model_dump_json(),
                f"2026-11-22T10:00:00+00:00",
            ),
        )


def test_embedding_retrieval_ranks_paraphrase_above_unrelated_decision(tmp_path):
    database = create_database(
        tmp_path / "paraphrases.db",
        [
            ("paraphrase", "2026-11-20", "launch", "2026-11-20T10:00:00+00:00"),
            ("unrelated", "2026-11-19", "launch", "2026-11-19T10:00:00+00:00"),
            ("current", "2026-11-22", "launch", "2026-11-22T10:00:00+00:00"),
        ],
    )
    embedder = FakeEmbedder()
    paraphrase_id = add_decision(
        database, "paraphrase", "No new features in this release", embedder=embedder
    )
    add_decision(database, "unrelated", "Change pricing tiers", embedder=embedder)
    current_id = add_decision(database, "current", "Freeze scope", embedder=embedder)

    with database.connect() as connection:
        result = retrieve_related_decisions(
            connection,
            current_id,
            embedder,
            minimum_similarity=0.5,
        )

    assert result is not None
    assert result.related[0].id == paraphrase_id
    assert result.related[0].method == "embedding"
    assert result.related[0].source_quote == "No new features in this release"
    assert result.related[0].meeting_date.isoformat() == "2026-11-20"


def test_unscoped_meeting_retrieves_across_all_projects(tmp_path):
    database = create_database(
        tmp_path / "unscoped.db",
        [
            ("project-a", "2026-11-20", "project-a", "2026-11-20T10:00:00+00:00"),
            ("project-b", "2026-11-19", "project-b", "2026-11-19T10:00:00+00:00"),
            ("current", "2026-11-22", None, "2026-11-22T10:00:00+00:00"),
        ],
    )
    embedder = FakeEmbedder()
    add_decision(database, "project-a", "Freeze scope", embedder=embedder)
    add_decision(database, "project-b", "Freeze scope", embedder=embedder)
    current_id = add_decision(database, "current", "Freeze scope", embedder=embedder)

    with database.connect() as connection:
        result = retrieve_related_decisions(
            connection, current_id, embedder, minimum_similarity=0.5
        )

    assert result is not None
    assert {item.project_id for item in result.related} == {"project-a", "project-b"}


def test_scoped_meeting_retrieves_same_project_decisions(tmp_path):
    database = create_database(
        tmp_path / "scoped-same.db",
        [
            ("same", "2026-11-20", "project-a", "2026-11-20T10:00:00+00:00"),
            ("other", "2026-11-19", "project-b", "2026-11-19T10:00:00+00:00"),
            ("current", "2026-11-22", "project-a", "2026-11-22T10:00:00+00:00"),
        ],
    )
    embedder = FakeEmbedder()
    same_id = add_decision(database, "same", "Freeze scope", embedder=embedder)
    add_decision(database, "other", "Freeze scope", embedder=embedder)
    current_id = add_decision(database, "current", "Freeze scope", embedder=embedder)

    with database.connect() as connection:
        result = retrieve_related_decisions(
            connection, current_id, embedder, minimum_similarity=0.5
        )

    assert result is not None
    assert [item.id for item in result.related] == [same_id]


def test_scoped_meeting_also_retrieves_unscoped_legacy_decisions(tmp_path):
    database = create_database(
        tmp_path / "scoped-legacy.db",
        [
            ("legacy", "2026-11-20", None, "2026-11-20T10:00:00+00:00"),
            ("other", "2026-11-19", "project-b", "2026-11-19T10:00:00+00:00"),
            ("current", "2026-11-22", "project-a", "2026-11-22T10:00:00+00:00"),
        ],
    )
    embedder = FakeEmbedder()
    legacy_id = add_decision(database, "legacy", "Freeze scope", embedder=embedder)
    add_decision(database, "other", "Freeze scope", embedder=embedder)
    current_id = add_decision(database, "current", "Freeze scope", embedder=embedder)

    with database.connect() as connection:
        result = retrieve_related_decisions(
            connection, current_id, embedder, minimum_similarity=0.5
        )

    assert result is not None
    assert [item.id for item in result.related] == [legacy_id]
    assert result.related[0].project_id is None


def test_excludes_superseded_rejected_and_same_meeting_decisions(tmp_path):
    database = create_database(
        tmp_path / "statuses.db",
        [
            ("superseded", "2026-11-20", None, "2026-11-20T10:00:00+00:00"),
            ("rejected", "2026-11-19", None, "2026-11-19T10:00:00+00:00"),
            ("excepted", "2026-11-18", None, "2026-11-18T10:00:00+00:00"),
            ("active", "2026-11-17", None, "2026-11-17T10:00:00+00:00"),
            ("current", "2026-11-22", None, "2026-11-22T10:00:00+00:00"),
        ],
    )
    embedder = FakeEmbedder()
    add_decision(database, "superseded", "Freeze scope", status="superseded", embedder=embedder)
    add_decision(database, "rejected", "Freeze scope", status="rejected", embedder=embedder)
    excepted_id = add_decision(database, "excepted", "Freeze scope", status="excepted", embedder=embedder)
    active_id = add_decision(database, "active", "Freeze scope", embedder=embedder)
    add_decision(database, "current", "Freeze scope", embedder=embedder)
    with database.connect() as connection:
        connection.execute(
            "INSERT INTO decisions (id, meeting_id, text, project_id, source_quote, meeting_date, status, normalized_text, created_at) "
            "VALUES ('same-meeting-extra', 'current', 'Freeze scope again', NULL, 'same meeting', '2026-11-22', 'active', 'freeze scope again', '2026-11-22T10:00:00+00:00')"
        )
        current_id = connection.execute(
            "SELECT id FROM decisions WHERE meeting_id='current' AND normalized_text='freeze scope'"
        ).fetchone()["id"]
        connection.commit()
        result = retrieve_related_decisions(
            connection, current_id, embedder, minimum_similarity=0.5
        )

    assert result is not None
    assert {item.id for item in result.related} == {active_id, excepted_id}


def test_retrieval_returns_at_most_five_results(tmp_path):
    meetings = [
        (f"prior-{index}", f"2026-11-{20-index:02d}", None, f"2026-11-{20-index:02d}T10:00:00+00:00")
        for index in range(7)
    ]
    meetings.append(("current", "2026-11-22", None, "2026-11-22T10:00:00+00:00"))
    database = create_database(tmp_path / "top-five.db", meetings)
    embedder = FakeEmbedder()
    for index in range(7):
        add_decision(database, f"prior-{index}", f"Unrelated statement {index}", embedder=embedder)
    current_id = add_decision(database, "current", "Current statement", embedder=embedder)

    with database.connect() as connection:
        result = retrieve_related_decisions(
            connection,
            current_id,
            embedder,
            minimum_similarity=0,
        )

    assert result is not None
    assert len(result.related) == 5


def test_decision_backfill_is_idempotent(tmp_path):
    database = SQLiteDatabase(tmp_path / "backfill.db")
    database.initialize()
    analysis = MeetingAnalysis(
        summary="Decisions.",
        decisions=[
            DecisionExtraction(
                decision="Freeze launch scope",
                evidence_text="The team agreed to freeze launch scope.",
                confidence="high",
            )
        ],
        action_items=[],
    )
    add_meeting(database, "legacy", analysis, "launch")
    embedder = FakeEmbedder()

    first_insert_count = backfill_decisions(database, embedder)
    second_insert_count = backfill_decisions(database, embedder)
    with database.connect() as connection:
        count = connection.execute(
            "SELECT COUNT(*) AS count FROM decisions WHERE meeting_id='legacy'"
        ).fetchone()["count"]

    assert first_insert_count == 1
    assert second_insert_count == 0
    assert count == 1


def test_embedder_failure_falls_back_and_records_method(tmp_path):
    database = create_database(
        tmp_path / "fallback.db",
        [
            ("prior", "2026-11-20", None, "2026-11-20T10:00:00+00:00"),
            ("current", "2026-11-22", None, "2026-11-22T10:00:00+00:00"),
        ],
    )
    failing_embedder = RaisingEmbedder()
    prior_id = add_decision(
        database, "prior", "Freeze the launch scope", embedder=failing_embedder
    )
    current_id = add_decision(
        database, "current", "Freeze the launch scope", embedder=failing_embedder
    )

    with database.connect() as connection:
        result = retrieve_related_decisions(
            connection,
            current_id,
            RaisingEmbedder(),
            minimum_similarity=0.1,
        )

    assert result is not None
    assert result.related[0].id == prior_id
    assert result.related[0].method == "token_overlap"


def test_similarity_threshold_is_respected(tmp_path):
    database = create_database(
        tmp_path / "threshold.db",
        [
            ("prior", "2026-11-20", None, "2026-11-20T10:00:00+00:00"),
            ("current", "2026-11-22", None, "2026-11-22T10:00:00+00:00"),
        ],
    )
    add_decision(database, "prior", "Freeze scope", embedder=FakeEmbedder())
    current_id = add_decision(
        database, "current", "Feature scope", embedder=FakeEmbedder()
    )

    with database.connect() as connection:
        result = retrieve_related_decisions(
            connection,
            current_id,
            FakeEmbedder(),
            minimum_similarity=0.9,
        )

    assert result is not None
    assert result.related == []


def test_legacy_meeting_migrates_and_remains_readable(tmp_path):
    database_path = tmp_path / "legacy.db"
    with closing(sqlite3.connect(database_path)) as connection:
        connection.execute(
            """
            CREATE TABLE meetings (
                id TEXT PRIMARY KEY, title TEXT NOT NULL, meeting_date TEXT,
                transcript TEXT NOT NULL, analysis_status TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            "INSERT INTO meetings VALUES ('old', 'Old meeting', '2026-11-20', 'Transcript', 'not_started', '2026-11-20T10:00:00+00:00')"
        )
        connection.commit()
    app = create_app(database_path)

    with authenticated_client(app) as client:
        response = client.get("/api/meetings/old")
        with closing(app.state.database.connect()) as connection:
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(meetings)")
            }

    assert response.status_code == 200
    assert response.json()["project_id"] is None
    assert "project_id" in columns


def test_related_decisions_debug_endpoint_is_read_only(tmp_path):
    app = create_app(tmp_path / "related-api.db")
    embedder = FakeEmbedder()
    app.state.decision_embedder = embedder
    database = app.state.database
    database.initialize()
    with database.connect() as connection:
        connection.execute(
            "INSERT INTO meetings (id, title, meeting_date, transcript, analysis_status, created_at) "
            "VALUES ('old', 'Old', '2026-11-20', 'quote', 'completed', '2026-11-20T10:00:00+00:00')"
        )
        connection.execute(
            "INSERT INTO meetings (id, title, meeting_date, transcript, analysis_status, created_at) "
            "VALUES ('new', 'New', '2026-11-22', 'quote', 'completed', '2026-11-22T10:00:00+00:00')"
        )
        connection.commit()
    old_id = add_decision(
        database, "old", "Freeze scope", "Old source quote", embedder=embedder
    )
    new_id = add_decision(
        database, "new", "Freeze scope", "New source quote", embedder=embedder
    )
    with database.connect() as connection:
        connection.execute("UPDATE decisions SET embedding = NULL WHERE id IN (?, ?)", (old_id, new_id))
        connection.commit()

    with authenticated_client(app) as client:
        response = client.get(f"/api/decisions/{new_id}/related")
        missing = client.get("/api/decisions/missing/related")
    with database.connect() as connection:
        embeddings = connection.execute(
            "SELECT embedding FROM decisions WHERE id IN (?, ?)",
            (old_id, new_id),
        ).fetchall()

    assert response.status_code == 200
    assert response.json()["source_quote"] == "New source quote"
    assert response.json()["related"][0]["id"] == old_id
    assert response.json()["related"][0]["source_quote"] == "Old source quote"
    assert response.json()["related"][0]["method"] == "embedding"
    assert missing.status_code == 404
    assert all(row["embedding"] is None for row in embeddings)


def test_new_analysis_is_written_to_decision_memory_and_project_can_be_edited(tmp_path):
    app = create_app(tmp_path / "analysis-memory.db")
    app.state.decision_embedder = FakeEmbedder()
    analysis = MeetingAnalysis(
        summary="Scope decision.",
        decisions=[
            DecisionExtraction(
                decision="Freeze launch scope",
                evidence_text="We agreed to freeze launch scope.",
                confidence="high",
            )
        ],
        action_items=[],
    )

    class FakeAnalysis:
        def analyze(self, **_):
            return analysis

    app.state.analysis_service = FakeAnalysis()
    with authenticated_client(app) as client:
        created = client.post(
            "/api/meetings",
            json={
                "title": "Launch sync",
                "meeting_date": "2026-11-22",
                "project_id": "launch",
                "transcript": "We agreed to freeze launch scope.",
            },
        )
        meeting_id = created.json()["id"]
        analyzed = client.post(f"/api/meetings/{meeting_id}/analyze")
        with closing(app.state.database.connect()) as connection:
            decisions_count = connection.execute(
                "SELECT COUNT(*) FROM decisions WHERE meeting_id = ?",
                (meeting_id,),
            ).fetchone()[0]
        updated = client.patch(
            f"/api/meetings/{meeting_id}",
            json={"project_id": "launch-v2"},
        )
        with closing(app.state.database.connect()) as connection:
            indexed_project_id = connection.execute(
                "SELECT project_id FROM decisions WHERE meeting_id = ?",
                (meeting_id,),
            ).fetchone()["project_id"]

    assert created.json()["project_id"] == "launch"
    assert analyzed.status_code == 200
    assert decisions_count == 1
    assert updated.status_code == 200
    assert updated.json()["project_id"] == "launch-v2"
    assert indexed_project_id == "launch-v2"
