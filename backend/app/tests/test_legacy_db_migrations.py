"""
Regression tests for legacy SQLite schema migrations, conflict resolution audit
compatibility, and full app startup against an older database.
"""
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from app.db.database import SQLiteDatabase
from app.main import create_app
from app.tests.auth_helpers import authenticated_client


def _build_legacy_db(db_path: Path) -> None:
    """Create a Phase 12A-2-era database missing newer columns on audit/findings/decisions/tasks."""
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE meetings (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            meeting_date TEXT,
            transcript TEXT NOT NULL,
            analysis_status TEXT NOT NULL DEFAULT 'not_started',
            created_at TEXT NOT NULL
        );

        CREATE TABLE decisions (
            id TEXT PRIMARY KEY,
            meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
            text TEXT NOT NULL,
            topic TEXT,
            project_id TEXT,
            source_quote TEXT NOT NULL,
            speaker_name TEXT,
            meeting_date TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            superseded_by_decision_id TEXT REFERENCES decisions(id),
            embedding BLOB,
            embedding_model TEXT,
            normalized_text TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (meeting_id, normalized_text)
        );

        CREATE TABLE conflict_findings (
            id TEXT PRIMARY KEY,
            new_decision_id TEXT NOT NULL REFERENCES decisions(id),
            earlier_decision_id TEXT NOT NULL REFERENCES decisions(id),
            classification TEXT NOT NULL,
            reason TEXT NOT NULL,
            similarity REAL NOT NULL,
            retrieval_method TEXT NOT NULL,
            new_source_quote TEXT NOT NULL,
            earlier_source_quote TEXT NOT NULL,
            resolution_status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (new_decision_id, earlier_decision_id)
        );

        CREATE TABLE conflict_resolution_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            finding_id TEXT NOT NULL REFERENCES conflict_findings(id),
            choice TEXT NOT NULL,
            previous_new_status TEXT NOT NULL,
            previous_earlier_status TEXT NOT NULL,
            new_new_status TEXT NOT NULL,
            new_earlier_status TEXT NOT NULL,
            resolved_at TEXT NOT NULL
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
            approval_status TEXT NOT NULL DEFAULT 'proposed',
            task_status TEXT NOT NULL DEFAULT 'pending',
            approved_at TEXT,
            removed_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (meeting_id, source_item_key)
        );

        INSERT INTO meetings (id, title, meeting_date, transcript, analysis_status, created_at)
        VALUES
            ('m1', 'Earlier sync', '2026-11-01', 'Sara: Release is Dec 5.', 'completed', '2026-11-01T10:00:00+00:00'),
            ('m2', 'Later sync', '2026-11-05', 'Sara: Release moved to Dec 19.', 'completed', '2026-11-05T10:00:00+00:00');

        INSERT INTO decisions (
            id, meeting_id, text, source_quote, speaker_name, meeting_date,
            status, normalized_text, created_at
        ) VALUES
            ('d1', 'm1', 'Release is Dec 5.', 'Sara: Release is Dec 5.', 'Sara', '2026-11-01',
             'active', 'release is dec 5', '2026-11-01T10:00:00+00:00'),
            ('d2', 'm2', 'Release moved to Dec 19.', 'Sara: Release moved to Dec 19.', 'Sara', '2026-11-05',
             'active', 'release moved to dec 19', '2026-11-05T10:00:00+00:00'),
            ('d3', 'm1', 'Use SMS MFA.', 'Sara: Use SMS MFA.', 'Sara', '2026-11-01',
             'superseded', 'use sms mfa', '2026-11-01T10:00:00+00:00'),
            ('d4', 'm2', 'Use passkeys.', 'Sara: Use passkeys.', 'Sara', '2026-11-05',
             'active', 'use passkeys', '2026-11-05T10:00:00+00:00');

        INSERT INTO conflict_findings (
            id, new_decision_id, earlier_decision_id, classification, reason,
            similarity, retrieval_method, new_source_quote, earlier_source_quote,
            resolution_status, created_at
        ) VALUES
            ('f1', 'd2', 'd1', 'supersedes', 'Date moved.', 0.85, 'embedding',
             'Sara: Release moved to Dec 19.', 'Sara: Release is Dec 5.',
             'unresolved', '2026-11-05T10:01:00+00:00'),
            ('f2', 'd4', 'd3', 'supersedes', 'Passkeys replace SMS.', 0.82, 'embedding',
             'Sara: Use passkeys.', 'Sara: Use SMS MFA.',
             'resolved', '2026-11-05T10:01:00+00:00');

        INSERT INTO conflict_resolution_audit (
            id, finding_id, choice, previous_new_status, previous_earlier_status,
            new_new_status, new_earlier_status, resolved_at
        ) VALUES (
            1, 'f2', 'replace', 'active', 'active', 'active', 'superseded',
            '2026-11-05T10:02:00+00:00'
        );

        INSERT INTO tasks (
            id, meeting_id, source_item_key, description, owner, due_date,
            evidence_text, confidence, approval_status, task_status, created_at, updated_at
        ) VALUES (
            't1', 'm2', 'action_item:0', 'Update release calendar', 'Sara', '2026-11-10',
            'Sara: Release moved to Dec 19.', 'high', 'approved', 'pending',
            '2026-11-05T10:00:00+00:00', '2026-11-05T10:00:00+00:00'
        );
        """
    )
    conn.commit()
    conn.close()


def test_legacy_db_migrates_and_resolves_conflicts_and_serves_all_endpoints(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_full.db"
    _build_legacy_db(db_path)

    # Idempotent init runs cleanly twice without losing data
    db = SQLiteDatabase(db_path)
    db.initialize()
    db.initialize()

    app = create_app(db_path)
    with authenticated_client(app) as client:
        # 1. All main read endpoints return 200 on migrated legacy DB
        assert client.get("/api/meetings").status_code == 200
        assert client.get("/api/tasks").status_code == 200
        assert client.get("/api/decisions").status_code == 200
        assert client.get("/api/meetings/m2/conflicts").status_code == 200
        assert client.get("/api/reminders").status_code == 200
        assert client.get("/api/digests/weekly?week_start=2026-11-02").status_code == 200
        assert client.get("/api/people").status_code == 200

        # 2. Resolve unresolved finding f1 with replace
        res_replace = client.post(
            "/api/conflicts/f1/resolve",
            json={"choice": "replace", "change": False},
        )
        assert res_replace.status_code == 200
        assert res_replace.json()["resolution_status"] == "resolved"
        assert res_replace.json()["resolution_choice"] == "replace"

        # 3. Change resolution to keep_old with change=true
        res_keep = client.post(
            "/api/conflicts/f1/resolve",
            json={"choice": "keep_old", "change": True},
        )
        assert res_keep.status_code == 200
        assert res_keep.json()["resolution_choice"] == "keep_old"

        # 4. Change resolution to mark_exception with change=true
        res_exc = client.post(
            "/api/conflicts/f1/resolve",
            json={"choice": "mark_exception", "change": True},
        )
        assert res_exc.status_code == 200
        assert res_exc.json()["resolution_choice"] == "mark_exception"

        # 5. Change resolution on legacy pre-resolved finding f2 (where baseline_new_status is NULL)
        res_legacy_change = client.post(
            "/api/conflicts/f2/resolve",
            json={"choice": "keep_old", "change": True},
        )
        assert res_legacy_change.status_code == 200
        assert res_legacy_change.json()["resolution_choice"] == "keep_old"

        # 6. Clear JSON error for expected failures (not bare 500)
        not_found = client.post(
            "/api/conflicts/nonexistent/resolve",
            json={"choice": "replace"},
        )
        assert not_found.status_code == 404
        assert "detail" in not_found.json()

        already_resolved = client.post(
            "/api/conflicts/f1/resolve",
            json={"choice": "replace", "change": False},
        )
        assert already_resolved.status_code == 409
        assert "detail" in already_resolved.json()
