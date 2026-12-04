import sqlite3
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.db.database import SQLiteDatabase
from app.main import create_app
from app.tests.auth_helpers import authenticated_client
from app.schemas.analysis import (
    ActionItemExtraction,
    DecisionExtraction,
    MeetingAnalysis,
)
from app.schemas.conflicts import (
    ConflictClassificationOutput,
    ConflictResolutionRequest,
    DecisionPairClassification,
)
from app.services.decision_conflict_service import (
    ConflictResolutionError,
    GroqDecisionConflictService,
    decision_history,
    list_meeting_conflicts,
    resolve_conflict,
    run_conflict_detection,
)
from app.services.decision_memory_service import (
    index_analysis_decisions,
    retrieve_related_decisions,
)
from app.services.groq_service import GroqProviderError


class FakeEmbedder:
    def encode(self, texts: list[str]) -> list[bytes]:
        return [
            np.asarray([1.0, 0.0], dtype=np.float32).tobytes()
            for _ in texts
        ]


class FakeClassifier:
    def __init__(self, classification="contradicts", error=None):
        self.classification = classification
        self.error = error
        self.calls = 0

    def classify(self, new_decision, earlier_decisions):
        self.calls += 1
        if self.error:
            raise self.error
        return ConflictClassificationOutput(
            classifications=[
                DecisionPairClassification(
                    earlier_decision_id=item["id"],
                    classification=self.classification,
                    reason="The decisions address the same commitment.",
                )
                for item in earlier_decisions
            ]
        )


class FakeAnalysisService:
    def __init__(self, result):
        self.result = result

    def analyze(self, **_):
        return self.result


def test_groq_classifier_retries_malformed_output_once(caplog):
    client = Mock()
    client.chat.completions.create.side_effect = [
        SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content="not JSON"),
                    finish_reason="length",
                )
            ],
            usage=SimpleNamespace(
                completion_tokens=2048,
                completion_tokens_details=SimpleNamespace(reasoning_tokens=1750),
            ),
        ),
        SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content=(
                            '{"classifications":[{"earlier_decision_id":"old",'
                            '"classification":"contradicts",'
                            '"reason":"The decisions cannot both hold."}]}'
                        )
                    )
                )
            ]
        ),
    ]
    service = GroqDecisionConflictService(client, "openai/gpt-oss-120b")

    result = service.classify(
        {"id": "new", "text": "No new features"},
        [{"id": "old", "text": "Add features"}],
    )

    assert result.classifications[0].classification == "contradicts"
    assert client.chat.completions.create.call_count == 2
    log = caplog.text
    assert "call=conflict_classification" in log
    assert "finish_reason=length" in log
    assert "completion_tokens=2048" in log
    assert "reasoning_tokens=1750" in log
    assert "max_completion_tokens=2048" in log
    assert "response_length_chars=8" in log
    assert "validation_error_type=ValidationError" in log
    assert "validation_error_codes=json_invalid" in log
    assert "No new features" not in log
    assert "Add features" not in log
    schema = client.chat.completions.create.call_args.kwargs["response_format"]
    assert schema["json_schema"]["strict"] is True


def new_analysis(text, quote=None, actions=None):
    return MeetingAnalysis(
        summary="Meeting summary.",
        decisions=[
            DecisionExtraction(
                decision=text,
                evidence_text=quote or text,
                confidence="high",
                speaker_name="Mina",
                speaker_attribution_status="identified",
            )
        ],
        action_items=actions or [],
    )


def seed_database(path, meeting_ids=("earlier", "current")):
    database = SQLiteDatabase(path)
    database.initialize()
    with database.connect() as connection:
        for index, meeting_id in enumerate(meeting_ids):
            connection.execute(
                """
                INSERT INTO meetings (
                    id, title, meeting_date, transcript, analysis_status, created_at
                ) VALUES (?, ?, ?, 'Source transcript', 'completed', ?)
                """,
                (
                    meeting_id,
                    meeting_id,
                    f"2026-11-{20 + index:02d}",
                    f"2026-11-{20 + index:02d}T10:00:00+00:00",
                ),
            )
        connection.commit()
    return database


def add_decision(database, meeting_id, text, quote=None):
    with database.connect() as connection:
        index_analysis_decisions(
            connection,
            meeting_id,
            new_analysis(text, quote),
            FakeEmbedder(),
        )
        connection.commit()
        return connection.execute(
            "SELECT id FROM decisions WHERE meeting_id = ?",
            (meeting_id,),
        ).fetchone()["id"]


def create_finding(database, classification="contradicts"):
    database.initialize()
    earlier_id = add_decision(
        database, "earlier", "Keep the launch scope fixed", "Earlier source quote."
    )
    new_id = add_decision(
        database, "current", "Add no features to this launch", "New source quote."
    )
    classifier = FakeClassifier(classification=classification)
    with database.connect() as connection:
        count = run_conflict_detection(
            connection,
            "current",
            lambda: classifier,
            FakeEmbedder(),
        )
        finding = connection.execute(
            "SELECT id FROM conflict_findings WHERE new_decision_id = ?",
            (new_id,),
        ).fetchone()
    return earlier_id, new_id, finding["id"], classifier, count


def test_stores_each_classification_and_hides_unrelated_findings(tmp_path):
    database = seed_database(
        tmp_path / "classifications.db",
        ("prior-1", "prior-2", "prior-3", "prior-4", "current"),
    )
    for index in range(1, 5):
        add_decision(database, f"prior-{index}", f"Prior decision {index}")
    new_id = add_decision(database, "current", "New decision")
    classifications = ["consistent", "contradicts", "supersedes", "unrelated"]

    class MultiClassifier:
        def classify(self, new_decision, earlier_decisions):
            return ConflictClassificationOutput(
                classifications=[
                    DecisionPairClassification(
                        earlier_decision_id=item["id"],
                        classification=classifications[index],
                        reason="This is one classification sentence.",
                    )
                    for index, item in enumerate(earlier_decisions)
                ]
            )

    with database.connect() as connection:
        inserted = run_conflict_detection(
            connection,
            "current",
            MultiClassifier,
            FakeEmbedder(),
        )
        visible = list_meeting_conflicts(connection, "current")
        all_findings = list_meeting_conflicts(
            connection,
            "current",
            include_hidden=True,
        )

    assert inserted == 4
    assert {item.classification for item in all_findings.findings} == set(classifications)
    assert all(item.classification != "unrelated" for item in visible.findings)
    assert all_findings.unresolved_count == 2
    assert len(visible.findings) == 3


@pytest.mark.parametrize(
    ("choice", "new_status", "earlier_status", "new_related"),
    [
        ("keep_old", "rejected", "active", None),
        ("replace", "active", "superseded", None),
        ("mark_exception", "excepted", "active", "earlier"),
    ],
)
def test_each_resolution_updates_memory_and_audits(
    tmp_path,
    choice,
    new_status,
    earlier_status,
    new_related,
):
    database = seed_database(tmp_path / f"{choice}.db")
    earlier_id, new_id, finding_id, _, _ = create_finding(database)

    with database.connect() as connection:
        finding = resolve_conflict(
            connection,
            finding_id,
            ConflictResolutionRequest(choice=choice),
        )
        rows = connection.execute(
            "SELECT id, status, related_decision_id, superseded_by_decision_id "
            "FROM decisions WHERE id IN (?, ?)",
            (new_id, earlier_id),
        ).fetchall()
        audit_count = connection.execute(
            "SELECT COUNT(*) FROM conflict_resolution_audit WHERE finding_id = ?",
            (finding_id,),
        ).fetchone()[0]

    by_id = {row["id"]: row for row in rows}
    assert finding.resolution_status == "resolved"
    assert by_id[new_id]["status"] == new_status
    assert by_id[new_id]["related_decision_id"] == (
        earlier_id if choice == "mark_exception" else new_related
    )
    assert by_id[earlier_id]["status"] == earlier_status
    assert by_id[earlier_id]["superseded_by_decision_id"] == (
        new_id if choice == "replace" else None
    )
    assert audit_count == 1


def test_resolution_rolls_back_if_audit_insert_fails(tmp_path):
    database = seed_database(tmp_path / "rollback.db")
    earlier_id, new_id, finding_id, _, _ = create_finding(database)
    with database.connect() as connection:
        connection.execute(
            """
            CREATE TRIGGER reject_conflict_audit
            BEFORE INSERT ON conflict_resolution_audit
            BEGIN
                SELECT RAISE(ABORT, 'simulated audit failure');
            END
            """
        )
        connection.commit()
        with pytest.raises(sqlite3.IntegrityError, match="simulated audit failure"):
            resolve_conflict(
                connection,
                finding_id,
                ConflictResolutionRequest(choice="replace"),
            )
        statuses = connection.execute(
            "SELECT id, status, superseded_by_decision_id FROM decisions "
            "WHERE id IN (?, ?)",
            (earlier_id, new_id),
        ).fetchall()
        finding_status = connection.execute(
            "SELECT resolution_status FROM conflict_findings WHERE id = ?",
            (finding_id,),
        ).fetchone()["resolution_status"]
        audit_count = connection.execute(
            "SELECT COUNT(*) FROM conflict_resolution_audit"
        ).fetchone()[0]

    assert {row["status"] for row in statuses} == {"active"}
    assert all(row["superseded_by_decision_id"] is None for row in statuses)
    assert finding_status == "unresolved"
    assert audit_count == 0


def test_double_resolution_requires_change_and_change_is_audited(tmp_path):
    database = seed_database(tmp_path / "change-resolution.db")
    _, new_id, finding_id, _, _ = create_finding(database)
    with database.connect() as connection:
        resolve_conflict(
            connection,
            finding_id,
            ConflictResolutionRequest(choice="keep_old"),
        )
        with pytest.raises(ConflictResolutionError, match="already resolved"):
            resolve_conflict(
                connection,
                finding_id,
                ConflictResolutionRequest(choice="replace"),
            )
        changed = resolve_conflict(
            connection,
            finding_id,
            ConflictResolutionRequest(choice="replace", change=True),
        )
        history = decision_history(connection, new_id)

    assert changed.resolution_choice == "replace"
    assert history is not None
    assert len(history.audit) == 2
    assert history.status == "active"


def test_detection_rerun_is_idempotent(tmp_path):
    database = seed_database(tmp_path / "idempotent.db")
    _, new_id, _, classifier, first_count = create_finding(database)
    with database.connect() as connection:
        second_count = run_conflict_detection(
            connection,
            "current",
            lambda: classifier,
            FakeEmbedder(),
        )
        count = connection.execute(
            "SELECT COUNT(*) FROM conflict_findings WHERE new_decision_id = ?",
            (new_id,),
        ).fetchone()[0]

    assert first_count == 1
    assert second_count == 0
    assert count == 1


def test_analysis_survives_detection_failure_and_retry_succeeds(tmp_path):
    app = create_app(tmp_path / "retry.db")
    app.state.decision_embedder = FakeEmbedder()
    database = app.state.database
    database.initialize()
    with database.connect() as connection:
        connection.execute(
            """
            INSERT INTO meetings (
                id, title, meeting_date, transcript, analysis_status, created_at
            ) VALUES ('prior', 'Prior', '2026-11-20', 'Prior quote',
                      'completed', '2026-11-20T10:00:00+00:00')
            """
        )
        connection.commit()
    add_decision(database, "prior", "Keep the launch scope fixed")
    analysis = new_analysis("Add no features to this launch")
    app.state.analysis_service = FakeAnalysisService(analysis)
    app.state.conflict_classifier_factory = lambda: FakeClassifier(
        error=GroqProviderError(code="rate_limited")
    )

    with authenticated_client(app) as client:
        meeting = client.post(
            "/api/meetings",
            json={
                "title": "Current",
                "meeting_date": "2026-11-22",
                "transcript": "New quote",
            },
        ).json()
        analyzed = client.post(f"/api/meetings/{meeting['id']}/analyze")
        detail = client.get(f"/api/meetings/{meeting['id']}")
        failed_detection = client.get(
            f"/api/meetings/{meeting['id']}/conflicts"
        )
        app.state.conflict_classifier_factory = lambda: FakeClassifier()
        retried = client.post(
            f"/api/meetings/{meeting['id']}/conflicts/retry"
        )
        finding = retried.json()["findings"][0]
        resolved = client.post(
            f"/api/conflicts/{finding['id']}/resolve",
            json={"choice": "mark_exception"},
        )
        history = client.get(
            f"/api/decisions/{finding['new_decision_id']}/history"
        )

    assert analyzed.status_code == 200
    assert detail.json()["analysis_status"] == "completed"
    assert failed_detection.json()["detection_status"] == "failed"
    assert failed_detection.json()["error_code"] == "rate_limited"
    assert retried.status_code == 200
    assert retried.json()["detection_status"] == "completed"
    assert retried.json()["error_code"] is None
    assert len(retried.json()["findings"]) == 1
    assert resolved.status_code == 200
    assert resolved.json()["resolution_status"] == "resolved"
    assert history.status_code == 200
    assert history.json()["audit"][0]["choice"] == "mark_exception"


def test_task_exposes_non_blocking_unresolved_conflict_warning(tmp_path):
    app = create_app(tmp_path / "task-warning.db")
    app.state.decision_embedder = FakeEmbedder()
    database = app.state.database
    database.initialize()
    with database.connect() as connection:
        connection.execute(
            """
            INSERT INTO meetings (
                id, title, meeting_date, transcript, analysis_status, created_at
            ) VALUES ('prior', 'Prior', '2026-11-20', 'Old quote',
                      'completed', '2026-11-20T10:00:00+00:00')
            """
        )
        connection.commit()
    add_decision(database, "prior", "Keep the launch scope fixed")
    evidence = "Mina: The team agreed to freeze the launch scope."
    analysis = new_analysis(
        "Freeze the launch scope",
        evidence,
        [
            ActionItemExtraction(
                description="Keep the launch scope fixed",
                owner="Mina",
                due_date=None,
                due_date_text=None,
                evidence_text=evidence,
                confidence="high",
                speaker_name="Mina",
                speaker_attribution_status="identified",
            )
        ],
    )
    app.state.analysis_service = FakeAnalysisService(analysis)
    app.state.conflict_classifier_factory = lambda: FakeClassifier()

    with authenticated_client(app) as client:
        meeting = client.post(
            "/api/meetings",
            json={
                "title": "Current",
                "meeting_date": "2026-11-22",
                "transcript": evidence,
            },
        ).json()
        client.post(f"/api/meetings/{meeting['id']}/analyze")
        task = client.get(f"/api/meetings/{meeting['id']}/tasks").json()[0]
        approved = client.post(
            f"/api/meetings/{meeting['id']}/tasks/{task['id']}/approve"
        )

    assert task["source_decision_id"]
    assert task["has_unresolved_conflict"] is True
    assert approved.status_code == 200
    assert approved.json()["approval_status"] == "approved"
    assert approved.json()["has_unresolved_conflict"] is True


def test_superseded_decisions_are_not_retrieved_later(tmp_path):
    database = seed_database(
        tmp_path / "superseded-retrieval.db",
        ("earlier", "current", "future"),
    )
    earlier_id = add_decision(database, "earlier", "Keep the launch scope fixed")
    new_id = add_decision(database, "current", "Add no features to this launch")
    finding_id = None
    with database.connect() as connection:
        run_conflict_detection(
            connection,
            "current",
            lambda: FakeClassifier(classification="supersedes"),
            FakeEmbedder(),
        )
        finding_id = connection.execute(
            "SELECT id FROM conflict_findings WHERE new_decision_id = ?",
            (new_id,),
        ).fetchone()["id"]
        resolve_conflict(
            connection,
            finding_id,
            ConflictResolutionRequest(choice="replace"),
        )
    future_id = add_decision(database, "future", "Freeze scope for launch")

    with database.connect() as connection:
        related = retrieve_related_decisions(
            connection,
            future_id,
            FakeEmbedder(),
            minimum_similarity=0.1,
        )

    assert related is not None
    assert earlier_id not in {item.id for item in related.related}
    assert new_id in {item.id for item in related.related}


def test_legacy_meeting_migrates_with_conflict_tables(tmp_path):
    database_path = tmp_path / "legacy-conflicts.db"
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
            "INSERT INTO meetings VALUES "
            "('old', 'Old meeting', '2026-11-20', 'Transcript', 'not_started', "
            "'2026-11-20T10:00:00+00:00')"
        )
        connection.commit()
    database = SQLiteDatabase(database_path)
    database.initialize()

    app = create_app(database_path)
    with authenticated_client(app) as client:
        response = client.get("/api/meetings/old")
    with database.connect() as connection:
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }

    assert response.status_code == 200
    assert response.json()["id"] == "old"
    assert {"conflict_findings", "conflict_resolution_audit"} <= tables


def test_keep_old_replace_and_mark_exception_update_both_decisions_and_decision_log(
    tmp_path,
) -> None:
    database_path = tmp_path / "keep-test1.db"
    database = SQLiteDatabase(database_path)
    database.initialize()

    with database.connect() as conn:
        with conn:
            conn.execute(
                """
                INSERT INTO meetings (id, title, meeting_date, project_id, transcript, analysis_status, created_at)
                VALUES
                    ('m-notion', 'Notion baseline', '2026-11-10', 'KeepTest1', 'A: use Notion for all project documentation', 'completed', '2026-11-10T10:00:00+00:00'),
                    ('m-confluence', 'Confluence switch', '2026-11-26', 'KeepTest1', 'B: move all project documentation to Confluence', 'completed', '2026-11-26T10:00:00+00:00')
                """
            )
            conn.execute(
                """
                INSERT INTO decisions (
                    id, meeting_id, text, project_id, source_quote, speaker_name,
                    meeting_date, status, normalized_text, created_at
                ) VALUES
                    ('d-notion', 'm-notion', 'use Notion for all project documentation', 'KeepTest1',
                     'A: use Notion for all project documentation', 'A', '2026-11-10',
                     'active', 'use notion for all project documentation', '2026-11-10T10:00:00+00:00'),
                    ('d-confluence', 'm-confluence', 'move all project documentation to Confluence', 'KeepTest1',
                     'B: move all project documentation to Confluence', 'B', '2026-11-26',
                     'active', 'move all project documentation to confluence', '2026-11-26T10:00:00+00:00')
                """
            )
            conn.execute(
                """
                INSERT INTO conflict_findings (
                    id, new_decision_id, earlier_decision_id, classification, reason,
                    similarity, retrieval_method, new_source_quote, earlier_source_quote,
                    new_meeting_date, earlier_meeting_date, resolution_status, hidden, created_at
                ) VALUES (
                    'f-keep-test', 'd-confluence', 'd-notion', 'contradicts',
                    'Confluence contradicts Notion.', 0.88, 'embedding',
                    'B: move all project documentation to Confluence',
                    'A: use Notion for all project documentation',
                    '2026-11-26', '2026-11-10', 'unresolved', 0, '2026-11-26T10:01:00+00:00'
                )
                """
            )

    app = create_app(database_path)
    with authenticated_client(app) as client:
        # 1. keep_old: earlier=active, new=rejected
        r1 = client.post("/api/conflicts/f-keep-test/resolve", json={"choice": "keep_old"})
        assert r1.status_code == 200
        assert r1.json()["resolution_choice"] == "keep_old"

        log1 = client.get("/api/decisions?project_id=KeepTest1").json()["items"]
        statuses1 = {item["id"]: item["status"] for item in log1}
        assert statuses1 == {"d-notion": "active", "d-confluence": "rejected"}

        # 2. replace (change=true): earlier=superseded, new=active
        r2 = client.post(
            "/api/conflicts/f-keep-test/resolve",
            json={"choice": "replace", "change": True},
        )
        assert r2.status_code == 200
        log2 = client.get("/api/decisions?project_id=KeepTest1").json()["items"]
        statuses2 = {item["id"]: item["status"] for item in log2}
        assert statuses2 == {"d-notion": "superseded", "d-confluence": "active"}

        # 3. mark_exception (change=true): earlier=active, new=excepted
        res3 = client.post(
            "/api/conflicts/f-keep-test/resolve",
            json={"choice": "mark_exception", "change": True},
        )
        assert res3.status_code == 200
        log3 = client.get("/api/decisions?project_id=KeepTest1").json()["items"]
        statuses3 = {item["id"]: item["status"] for item in log3}
        assert statuses3 == {"d-notion": "active", "d-confluence": "excepted"}


def test_identical_restatement_stored_as_consistent_hidden_without_calling_groq(
    tmp_path,
) -> None:
    import re
    from app.services.decision_conflict_service import CONFLICT_PROMPT

    normalized_prompt = re.sub(r"\s+", " ", CONFLICT_PROMPT.lower())
    assert "restatements of the same decision are consistent, not supersedes" in normalized_prompt

    database_path = tmp_path / "restatement.db"
    database = SQLiteDatabase(database_path)
    database.initialize()

    with database.connect() as conn:
        with conn:
            conn.execute(
                """
                INSERT INTO meetings (id, title, meeting_date, project_id, transcript, analysis_status, created_at)
                VALUES
                    ('m1', 'Sync 1', '2026-11-10', 'Ops', 'A: Use PostgreSQL as primary DB.', 'completed', '2026-11-10T10:00:00+00:00'),
                    ('m2', 'Sync 2', '2026-11-20', 'Ops', 'B: Use PostgreSQL as primary DB.', 'completed', '2026-11-20T10:00:00+00:00')
                """
            )
            conn.execute(
                """
                INSERT INTO decisions (
                    id, meeting_id, text, project_id, source_quote, speaker_name,
                    meeting_date, status, normalized_text, created_at
                ) VALUES
                    ('d1', 'm1', 'Use PostgreSQL as primary DB.', 'Ops',
                     'A: Use PostgreSQL as primary DB.', 'A', '2026-11-10',
                     'active', 'use postgresql as primary db.', '2026-11-10T10:00:00+00:00'),
                    ('d2', 'm2', '  use postgresql as primary db. ', 'Ops',
                     'B: Use PostgreSQL as primary DB.', 'B', '2026-11-20',
                     'active', 'use postgresql as primary db.', '2026-11-20T10:00:00+00:00')
                """
            )

        classifier_calls = []

        def failing_if_called_factory():
            classifier_calls.append("called")
            raise AssertionError("Classifier must not be called for identical restatement")

        stored = run_conflict_detection(
            conn,
            "m2",
            failing_if_called_factory,
            FakeEmbedder(),
        )
        assert stored == 1
        assert classifier_calls == []

        row = conn.execute(
            "SELECT classification, resolution_status, hidden FROM conflict_findings WHERE new_decision_id = 'd2'"
        ).fetchone()
        assert row["classification"] == "consistent"
        assert row["resolution_status"] == "resolved"
        assert row["hidden"] == 1


def test_genuinely_changed_text_still_classified_normally(tmp_path) -> None:
    database_path = tmp_path / "changed.db"
    database = SQLiteDatabase(database_path)
    database.initialize()

    with database.connect() as conn:
        with conn:
            conn.execute(
                """
                INSERT INTO meetings (id, title, meeting_date, project_id, transcript, analysis_status, created_at)
                VALUES
                    ('m1', 'Sync 1', '2026-11-10', 'Ops', 'A: Use Notion for docs.', 'completed', '2026-11-10T10:00:00+00:00'),
                    ('m2', 'Sync 2', '2026-11-20', 'Ops', 'B: Switch from Notion to Confluence for docs.', 'completed', '2026-11-20T10:00:00+00:00')
                """
            )
            conn.execute(
                """
                INSERT INTO decisions (
                    id, meeting_id, text, project_id, source_quote, speaker_name,
                    meeting_date, status, normalized_text, created_at
                ) VALUES
                    ('d1', 'm1', 'Use Notion for docs.', 'Ops',
                     'A: Use Notion for docs.', 'A', '2026-11-10',
                     'active', 'use notion for docs.', '2026-11-10T10:00:00+00:00'),
                    ('d2', 'm2', 'Switch from Notion to Confluence for docs.', 'Ops',
                     'B: Switch from Notion to Confluence for docs.', 'B', '2026-11-20',
                     'active', 'switch from notion to confluence for docs.', '2026-11-20T10:00:00+00:00')
                """
            )

        classifier = FakeClassifier(classification="supersedes")
        stored = run_conflict_detection(
            conn,
            "m2",
            lambda: classifier,
            FakeEmbedder(),
        )
        assert stored == 1
        assert classifier.calls == 1

        row = conn.execute(
            "SELECT classification, resolution_status, hidden FROM conflict_findings WHERE new_decision_id = 'd2'"
        ).fetchone()
        assert row["classification"] == "supersedes"
        assert row["resolution_status"] == "unresolved"
        assert row["hidden"] == 0
