from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock
from uuid import uuid4

from fastapi.testclient import TestClient

from app.db.database import SQLiteDatabase
from app.main import create_app
from app.schemas.analysis import ActionItemExtraction, DecisionExtraction, MeetingAnalysis
from app.schemas.conflicts import ConflictClassificationOutput, DecisionPairClassification
from app.services.decision_memory_service import retrieve_related_decisions
from app.services.reminder_service import reconcile_reminders
from app.services.slack_service import SlackDeliveryService
from app.tests.auth_helpers import DEFAULT_TEST_PASSWORD, authenticated_client


class FakeEmbedder:
    def encode(self, texts: list[str]) -> list[bytes]:
        import numpy as np

        return [np.asarray([1.0, 0.0], dtype=np.float32).tobytes() for _ in texts]


class StubAnalysisService:
    def __init__(self, decision_text: str, quote: str, owner: str = "Asha") -> None:
        self.decision_text = decision_text
        self.quote = quote
        self.owner = owner

    def analyze(self, *, transcript: str, meeting_title: str, meeting_date: date | None) -> MeetingAnalysis:
        due = date.today() - timedelta(days=1)
        return MeetingAnalysis(
            summary="Scoped summary.",
            decisions=[
                DecisionExtraction(
                    decision=self.decision_text,
                    evidence_text=self.quote,
                    confidence="high",
                    speaker_name=self.owner,
                    speaker_attribution_status="identified",
                )
            ],
            action_items=[
                ActionItemExtraction(
                    description=f"Execute: {self.decision_text}",
                    owner=self.owner,
                    speaker_name=self.owner,
                    speaker_attribution_status="identified",
                    due_date=due,
                    due_date_text=due.isoformat(),
                    deadline_text=due.isoformat(),
                    deadline_certainty="explicit",
                    evidence_text=self.quote,
                    confidence="high",
                )
            ],
        )


def _conflict_classifier_factory():
    class _Classifier:
        def classify(self, new_decision: dict, earlier_decisions: list[dict]) -> ConflictClassificationOutput:
            return ConflictClassificationOutput(
                classifications=[
                    DecisionPairClassification(
                        earlier_decision_id=earlier["id"],
                        classification="contradicts",
                        reason="Conflicts with earlier decision.",
                    )
                    for earlier in earlier_decisions
                ]
            )

    return _Classifier()


def test_legacy_db_backfill_into_default_workspace_owned_by_earliest_admin(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_ws.db"
    with closing(sqlite3.connect(db_path)) as conn:
        conn.executescript(
            """
            CREATE TABLE users (
                id TEXT PRIMARY KEY,
                email TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'member',
                password_hash TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE people (
                id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                aliases TEXT NOT NULL DEFAULT '[]',
                email TEXT,
                timezone TEXT,
                trello_member_id TEXT,
                slack_user_id TEXT,
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE meetings (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                meeting_date TEXT,
                transcript TEXT NOT NULL,
                analysis_status TEXT NOT NULL DEFAULT 'not_started',
                created_at TEXT NOT NULL
            );
            CREATE TABLE trello_config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                workspace_id TEXT,
                workspace_name TEXT,
                board_id TEXT NOT NULL,
                board_name TEXT NOT NULL,
                list_id TEXT NOT NULL,
                list_name TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE notification_deliveries (
                id TEXT PRIMARY KEY,
                kind TEXT NOT NULL CHECK (kind IN ('reminder', 'digest')),
                dedupe_key TEXT NOT NULL UNIQUE,
                target_id TEXT,
                person_id TEXT,
                channel TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                attempts INTEGER NOT NULL DEFAULT 0,
                last_error TEXT,
                next_retry_at TEXT,
                sent_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        conn.execute(
            "INSERT INTO users VALUES ('u-member', 'm@test', 'Member', 'member', 'x', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO users VALUES ('u-admin-early', 'a1@test', 'Admin 1', 'admin', 'x', 1, '2026-01-02T00:00:00Z', '2026-01-02T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO users VALUES ('u-admin-late', 'a2@test', 'Admin 2', 'admin', 'x', 1, '2026-01-03T00:00:00Z', '2026-01-03T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO people VALUES ('p-1', 'Asha', '[]', NULL, NULL, NULL, NULL, 1, '2026-01-02T00:00:00Z', '2026-01-02T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO meetings VALUES ('m-1', 'Legacy Meeting', '2026-01-02', 'Transcript', 'not_started', '2026-01-02T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO trello_config VALUES (1, 'trello-org-1', 'Trello Org', 'b-1', 'Board 1', 'l-1', 'List 1', '2026-01-02T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO notification_deliveries VALUES ('nd-1', 'digest', 'digest:2026-01-05:p-1', '2026-01-05', 'p-1', '#chan', 'sent', 1, NULL, NULL, '2026-01-05T00:00:00Z', '2026-01-05T00:00:00Z', '2026-01-05T00:00:00Z')"
        )
        conn.commit()

    db = SQLiteDatabase(db_path)
    db.initialize()
    db.initialize()  # idempotent

    with closing(db.connect()) as conn:
        workspaces = conn.execute("SELECT * FROM workspaces").fetchall()
        assert len(workspaces) == 1
        default_ws = workspaces[0]
        assert default_ws["name"] == "Default workspace"
        assert default_ws["created_by"] == "u-admin-early"
        assert default_ws["is_default"] == 1

        owners = conn.execute(
            "SELECT user_id, role FROM workspace_members WHERE workspace_id = ?",
            (default_ws["id"],),
        ).fetchall()
        assert [(r["user_id"], r["role"]) for r in owners] == [("u-admin-early", "owner")]

        assert conn.execute("SELECT workspace_id FROM meetings WHERE id = 'm-1'").fetchone()["workspace_id"] == default_ws["id"]
        assert conn.execute("SELECT workspace_id FROM people WHERE id = 'p-1'").fetchone()["workspace_id"] == default_ws["id"]
        assert conn.execute("SELECT workspace_id FROM notification_deliveries WHERE id = 'nd-1'").fetchone()["workspace_id"] == default_ws["id"]

        trello_row = conn.execute("SELECT * FROM trello_config").fetchone()
        assert trello_row["workspace_id"] == default_ws["id"]
        assert trello_row["trello_workspace_id"] == "trello-org-1"
        assert trello_row["list_id"] == "l-1"


def test_first_login_personal_workspace_and_pending_invite_acceptance(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", "owner1@meetflow.test")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD", DEFAULT_TEST_PASSWORD)
    db_path = tmp_path / "login_ws.db"
    app = create_app(db_path)

    with TestClient(app) as client:
        login1 = client.post(
            "/api/auth/login",
            json={"email": "owner1@meetflow.test", "password": DEFAULT_TEST_PASSWORD},
        )
        assert login1.status_code == 200
        csrf1 = login1.json()["csrf_token"]
        ws_list1 = client.get("/api/workspaces").json()
        assert len(ws_list1) == 1
        ws1_id = ws_list1[0]["id"]

        # Create a second workspace and invite a future user before they ever log in
        created = client.post(
            "/api/workspaces",
            headers={"X-CSRF-Token": csrf1},
            json={"name": "Alpha Team"},
        )
        assert created.status_code == 201
        alpha_id = created.json()["id"]

        inv = client.post(
            f"/api/workspaces/{alpha_id}/invites",
            headers={"X-CSRF-Token": csrf1},
            json={"email": "invitee@meetflow.test", "role": "admin"},
        )
        assert inv.status_code == 201
        assert inv.json()["status"] == "pending"

        # Create a second admin user with no invites -> should get a personal workspace on login
        create_solo = client.post(
            "/api/users",
            headers={"X-CSRF-Token": csrf1},
            json={
                "email": "solo@meetflow.test",
                "display_name": "Solo Admin",
                "role": "admin",
                "password": DEFAULT_TEST_PASSWORD,
            },
        )
        assert create_solo.status_code == 201

        # Create the invited admin user -> should join Alpha Team instead of creating a personal workspace
        create_inv = client.post(
            "/api/users",
            headers={"X-CSRF-Token": csrf1},
            json={
                "email": "invitee@meetflow.test",
                "display_name": "Invitee Admin",
                "role": "admin",
                "password": DEFAULT_TEST_PASSWORD,
            },
        )
        assert create_inv.status_code == 201

    with TestClient(app) as solo_client:
        res = solo_client.post(
            "/api/auth/login",
            json={"email": "solo@meetflow.test", "password": DEFAULT_TEST_PASSWORD},
        )
        assert res.status_code == 200
        solo_ws = solo_client.get("/api/workspaces").json()
        assert len(solo_ws) == 1
        assert solo_ws[0]["id"] not in {ws1_id, alpha_id}
        assert solo_ws[0]["role"] == "owner"

    with TestClient(app) as inv_client:
        res = inv_client.post(
            "/api/auth/login",
            json={"email": "invitee@meetflow.test", "password": DEFAULT_TEST_PASSWORD},
        )
        assert res.status_code == 200
        inv_ws = inv_client.get("/api/workspaces").json()
        assert len(inv_ws) == 1
        assert inv_ws[0]["id"] == alpha_id
        assert inv_ws[0]["role"] == "admin"

        with closing(app.state.database.connect()) as conn:
            inv_row = conn.execute(
                "SELECT status, accepted_at FROM workspace_invites WHERE email = 'invitee@meetflow.test'"
            ).fetchone()
            assert inv_row["status"] == "accepted"
            assert inv_row["accepted_at"] is not None


def test_workspace_full_isolation_across_endpoints_memory_and_jobs(tmp_path: Path) -> None:
    app = create_app(tmp_path / "isolation.db")
    app.state.decision_embedder = FakeEmbedder()
    app.state.conflict_classifier_factory = _conflict_classifier_factory

    with authenticated_client(app, role="admin", email="admin-a@meetflow.test") as client_a:
        ws_a_res = client_a.post("/api/workspaces", json={"name": "Workspace A"})
        assert ws_a_res.status_code == 201
        ws_a = ws_a_res.json()["id"]

        ws_b_res = client_a.post("/api/workspaces", json={"name": "Workspace B"})
        assert ws_b_res.status_code == 201
        ws_b = ws_b_res.json()["id"]

        headers_a = {"X-Workspace-Id": ws_a}
        headers_b = {"X-Workspace-Id": ws_b}

        # Non-member cannot access another workspace
        with authenticated_client(app, role="admin", email="outsider@meetflow.test") as outsider:
            assert outsider.get("/api/meetings", headers=headers_a).status_code == 404
            assert outsider.get(f"/api/workspaces/{ws_a}/members").status_code == 404

        # People with same display name allowed in separate workspaces and isolated
        p_a = client_a.post("/api/people", headers=headers_a, json={"display_name": "Asha", "slack_user_id": "U-A"}).json()
        p_b = client_a.post("/api/people", headers=headers_b, json={"display_name": "Asha", "slack_user_id": "U-B"}).json()
        assert client_a.get(f"/api/people/{p_b['id']}", headers=headers_a).status_code == 404
        assert len(client_a.get("/api/people", headers=headers_a).json()) == 1

        # Independent Trello configs per workspace
        discovery_stub = MagicMock()
        discovery_stub.discover.return_value = {
            "member": {"id": "tm1", "name": "TM"},
            "workspaces": [],
            "personal_boards": [
                {"id": "b1", "name": "Board 1", "lists": [{"id": "l1", "name": "List 1"}]},
                {"id": "b2", "name": "Board 2", "lists": [{"id": "l2", "name": "List 2"}]},
            ],
        }
        app.state.trello_discovery_service = discovery_stub
        assert client_a.put("/api/trello/config", headers=headers_a, json={"board_id": "b1", "list_id": "l1"}).status_code == 200
        assert client_a.put("/api/trello/config", headers=headers_b, json={"board_id": "b2", "list_id": "l2"}).status_code == 200
        assert client_a.get("/api/trello/discovery", headers=headers_a).json()["configured"]["list_id"] == "l1"
        assert client_a.get("/api/trello/discovery", headers=headers_b).json()["configured"]["list_id"] == "l2"

        # Meetings, analysis, conflict detection & decision memory isolation (same project_id!)
        app.state.analysis_service = StubAnalysisService(
            "Launch pricing stays free for Q4.",
            "Asha: Launch pricing stays free for Q4.",
        )
        m_a1 = client_a.post(
            "/api/meetings",
            headers=headers_a,
            json={"title": "A1", "meeting_date": "2026-11-01", "project_id": "shared-proj", "transcript": "Asha: Launch pricing stays free for Q4."},
        ).json()
        assert client_a.post(f"/api/meetings/{m_a1['id']}/analyze", headers=headers_a).status_code == 200

        # Workspace B earlier meeting should NOT match Workspace A meeting or vice versa
        app.state.analysis_service = StubAnalysisService(
            "Charge 499 INR per month starting now.",
            "Asha: Charge 499 INR per month starting now.",
        )
        m_b1 = client_a.post(
            "/api/meetings",
            headers=headers_b,
            json={"title": "B1", "meeting_date": "2026-11-10", "project_id": "shared-proj", "transcript": "Asha: Charge 499 INR per month starting now."},
        ).json()
        assert client_a.post(f"/api/meetings/{m_b1['id']}/analyze", headers=headers_b).status_code == 200

        # Second meeting in Workspace A detects conflict ONLY against Workspace A's m_a1 (0 against m_b1!)
        m_a2 = client_a.post(
            "/api/meetings",
            headers=headers_a,
            json={"title": "A2", "meeting_date": "2026-11-12", "project_id": "shared-proj", "transcript": "Asha: Charge 499 INR per month starting now."},
        ).json()
        assert client_a.post(f"/api/meetings/{m_a2['id']}/analyze", headers=headers_a).status_code == 200

        conflicts_b = client_a.get(f"/api/meetings/{m_b1['id']}/conflicts", headers=headers_b).json()
        assert conflicts_b["findings"] == []

        conflicts_a2 = client_a.get(f"/api/meetings/{m_a2['id']}/conflicts", headers=headers_a).json()
        assert len(conflicts_a2["findings"]) == 1
        finding_a_id = conflicts_a2["findings"][0]["id"]

        # SQL-level related decisions check: decision in B must return 0 related from A
        decs_b = client_a.get("/api/decisions", headers=headers_b).json()["items"]
        assert len(decs_b) == 1
        dec_b_id = decs_b[0]["id"]
        with closing(app.state.database.connect()) as conn:
            related_b = retrieve_related_decisions(conn, dec_b_id, embedder=FakeEmbedder(), workspace_id=ws_b)
            assert related_b is not None
            assert related_b.related == []

        # Cross-workspace 404s for meeting, tasks, decisions, conflicts, comparisons
        assert client_a.get(f"/api/meetings/{m_b1['id']}", headers=headers_a).status_code == 404
        assert client_a.get(f"/api/meetings/{m_b1['id']}/tasks", headers=headers_a).status_code == 404
        assert client_a.get(f"/api/meetings/{m_b1['id']}/conflicts", headers=headers_a).status_code == 404
        assert client_a.get(f"/api/meetings/{m_b1['id']}/comparisons", headers=headers_a).status_code == 404
        assert client_a.get(f"/api/decisions/{dec_b_id}/related", headers=headers_a).status_code == 404
        assert client_a.get(f"/api/decisions/{dec_b_id}/history", headers=headers_a).status_code == 404
        assert client_a.post(
            f"/api/conflicts/{finding_a_id}/resolve",
            headers=headers_b,
            json={"choice": "keep_old"},
        ).status_code == 404

        # Approve task in A and B, verify tasks/reminders/digests/Slack job isolation
        t_a = client_a.get(f"/api/meetings/{m_a1['id']}/tasks", headers=headers_a).json()[0]
        t_b = client_a.get(f"/api/meetings/{m_b1['id']}/tasks", headers=headers_b).json()[0]
        assert client_a.post(f"/api/meetings/{m_a1['id']}/tasks/{t_a['id']}/approve", headers=headers_a).status_code == 200
        assert client_a.post(f"/api/meetings/{m_b1['id']}/tasks/{t_b['id']}/approve", headers=headers_b).status_code == 200

        assert [t["id"] for t in client_a.get("/api/tasks", headers=headers_a).json()] == [t_a["id"]]
        assert [t["id"] for t in client_a.get("/api/tasks", headers=headers_b).json()] == [t_b["id"]]
        assert client_a.patch(f"/api/tasks/{t_b['id']}", headers=headers_a, json={"task_status": "completed"}).status_code == 404

        # Reconcile reminders across ALL workspaces and send via mock Slack client
        sent_messages: list[tuple[str, str]] = []

        class MockSlack(SlackDeliveryService):
            def __init__(self) -> None:
                super().__init__(webhook_url="https://hooks.slack.com/services/T00/B00/SECRET")

            def send_message(self, *, channel: str, text: str, slack_user_id: str | None = None) -> None:
                sent_messages.append((channel, text))

        app.state.slack_service = MockSlack()
        delivered = reconcile_reminders(app.state.database, slack_service=app.state.slack_service)
        assert delivered >= 2

        rem_a = client_a.get("/api/reminders", headers=headers_a).json()
        rem_b = client_a.get("/api/reminders", headers=headers_b).json()
        assert all(item["meeting_id"] in {m_a1["id"], m_a2["id"]} for item in rem_a["notifications"])
        assert all(item["meeting_id"] == m_b1["id"] for item in rem_b["notifications"])

        # Cross-workspace dismiss / retry-slack returns 0 / 404
        rem_b_id = rem_b["notifications"][0]["id"]
        assert client_a.post(f"/api/reminders/{rem_b_id}/retry-slack", headers=headers_a).status_code == 404
        assert client_a.post("/api/reminders/dismiss", headers=headers_a, json={"reminder_ids": [rem_b_id]}).json()["dismissed"] == 0

        # Weekly digests are isolated per workspace even on identical week_start
        monday = (date.today() - timedelta(days=date.today().weekday())).isoformat()
        digest_a = client_a.get(f"/api/digests/weekly?week_start={monday}", headers=headers_a).json()
        digest_b = client_a.get(f"/api/digests/weekly?week_start={monday}", headers=headers_b).json()
        assert digest_a["owners"][0]["person_id"] == p_a["id"]
        assert digest_b["owners"][0]["person_id"] == p_b["id"]
        assert client_a.post(
            "/api/digests/weekly/send",
            headers=headers_a,
            json={"week_start": monday, "person_id": p_a["id"], "owner": "Asha", "confirm": True},
        ).json()["status"] == "sent"
        assert client_a.post(
            "/api/digests/weekly/send",
            headers=headers_b,
            json={"week_start": monday, "person_id": p_b["id"], "owner": "Asha", "confirm": True},
        ).json()["status"] == "sent"


def test_workspace_member_management_roles_and_last_owner_guard(tmp_path: Path) -> None:
    app = create_app(tmp_path / "members.db")
    with authenticated_client(app, role="admin", email="ws-owner@meetflow.test") as owner_client:
        ws = owner_client.post("/api/workspaces", json={"name": "Core Team"}).json()
        ws_id = ws["id"]

        # Create invite & revoke it
        inv1 = owner_client.post(
            f"/api/workspaces/{ws_id}/invites",
            json={"email": "temp@meetflow.test", "role": "member"},
        )
        assert inv1.status_code == 201
        rev = owner_client.delete(f"/api/workspaces/{ws_id}/invites/{inv1.json()['id']}")
        assert rev.status_code == 200
        assert rev.json()["status"] == "revoked"

        # Invite another user who accepts on login
        inv2 = owner_client.post(
            f"/api/workspaces/{ws_id}/invites",
            json={"email": "teammate@meetflow.test", "role": "member"},
        )
        assert inv2.status_code == 201
        owner_client.post(
            "/api/users",
            json={
                "email": "teammate@meetflow.test",
                "display_name": "Teammate",
                "role": "member",
                "password": DEFAULT_TEST_PASSWORD,
            },
        )

        # Last owner cannot be demoted or removed
        with closing(app.state.database.connect()) as conn:
            owner_user_id = conn.execute(
                "SELECT id FROM users WHERE email = 'ws-owner@meetflow.test'"
            ).fetchone()["id"]
            teammate_id = conn.execute(
                "SELECT id FROM users WHERE email = 'teammate@meetflow.test'"
            ).fetchone()["id"]
            conn.execute(
                "INSERT INTO workspace_members (workspace_id, user_id, role, joined_at) VALUES (?, ?, 'member', '2026-01-01T00:00:00Z')",
                (ws_id, teammate_id),
            )
            conn.commit()

        assert owner_client.patch(
            f"/api/workspaces/{ws_id}/members/{owner_user_id}",
            json={"role": "admin"},
        ).status_code == 409
        assert owner_client.delete(
            f"/api/workspaces/{ws_id}/members/{owner_user_id}"
        ).status_code == 409

        # Workspace member gets 403 on member management
        with authenticated_client(app, role="member", email="teammate@meetflow.test") as member_client:
            assert member_client.post(
                f"/api/workspaces/{ws_id}/invites",
                json={"email": "x@meetflow.test", "role": "member"},
            ).status_code == 403

        # Promote teammate to owner, then remove teammate and check audit log
        promoted = owner_client.patch(
            f"/api/workspaces/{ws_id}/members/{teammate_id}",
            json={"role": "owner"},
        )
        assert promoted.status_code == 200
        assert promoted.json()["role"] == "owner"

        removed = owner_client.delete(f"/api/workspaces/{ws_id}/members/{teammate_id}")
        assert removed.status_code == 204

        audit_actions = {
            entry["action"]
            for entry in owner_client.get(
                "/api/admin/audit-log", headers={"X-Workspace-Id": ws_id}
            ).json()
        }
        assert {
            "workspace.created",
            "workspace.invite_created",
            "workspace.invite_revoked",
            "workspace.member_role_updated",
            "workspace.member_removed",
        }.issubset(audit_actions)


def test_workspace_role_gating_allows_global_member_workspace_owner_and_blocks_workspace_member(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("ADMIN_SECRET", "workspace-rbac-backup-secret")
    app = create_app(tmp_path / "ws_rbac.db")

    discovery_stub = MagicMock()
    discovery_stub.discover.return_value = {
        "member": {"id": "tm1", "name": "TM"},
        "workspaces": [],
        "personal_boards": [
            {"id": "b1", "name": "Board 1", "lists": [{"id": "l1", "name": "List 1"}]}
        ],
    }
    app.state.trello_discovery_service = discovery_stub

    class _OkSlack(SlackDeliveryService):
        def __init__(self) -> None:
            super().__init__(webhook_url="https://hooks.slack.com/services/T00/B00/SECRET")

        def send_test_message(self) -> str:
            return "slack_webhook"

        def send_message(self, *, channel: str, text: str, slack_user_id: str | None = None) -> None:
            return None

    app.state.slack_service = _OkSlack()

    # Global member owns their workspace -> CAN configure Trello/Slack, send digest, manage People & workspace members
    with authenticated_client(app, role="member", email="global-member-owner@meetflow.test") as ws_owner:
        my_workspaces = ws_owner.get("/api/workspaces").json()
        ws_id = my_workspaces[0]["id"]
        assert my_workspaces[0]["role"] == "owner"

        # Workspace-admin routes SUCCEED for workspace owner despite global role=='member'
        assert ws_owner.get("/api/trello/discovery").status_code == 200
        assert ws_owner.put("/api/trello/config", json={"board_id": "b1", "list_id": "l1"}).status_code == 200
        assert ws_owner.get("/api/settings/slack").status_code == 200
        assert ws_owner.post("/api/settings/slack/test").status_code == 200

        person_res = ws_owner.post("/api/people", json={"display_name": "Neha", "aliases": []})
        assert person_res.status_code == 201
        person_id = person_res.json()["id"]
        assert ws_owner.patch(f"/api/people/{person_id}", json={"timezone": "Asia/Kolkata"}).status_code == 200

        # Seed an active decision/task or unassigned digest entry, or add a meeting & verify digest send passes role gate
        monday = (date.today() - timedelta(days=date.today().weekday())).isoformat()
        with closing(app.state.database.connect()) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO meetings (id, workspace_id, title, meeting_date, transcript, analysis_status, created_at)
                    VALUES ('m-digest', ?, 'Weekly sync', ?, 'Neha: Ship it.', 'completed', ?)
                    """,
                    (ws_id, monday, datetime.now(timezone.utc).isoformat()),
                )
                conn.execute(
                    """
                    INSERT INTO tasks (
                        id, meeting_id, source_item_key, description, owner, owner_person_id,
                        due_date, approval_status, task_status, evidence_text, confidence, created_at, updated_at
                    ) VALUES ('t-digest', 'm-digest', 'k1', 'Ship release', 'Neha', ?, ?, 'approved', 'pending', 'Neha: Ship it.', 'high', ?, ?)
                    """,
                    (person_id, monday, datetime.now(timezone.utc).isoformat(), datetime.now(timezone.utc).isoformat()),
                )
        send_res = ws_owner.post(
            "/api/digests/weekly/send",
            json={"week_start": monday, "person_id": person_id, "owner": "Neha", "confirm": True},
        )
        assert send_res.status_code == 200
        assert send_res.json()["status"] == "sent"

        inv_res = ws_owner.post(
            f"/api/workspaces/{ws_id}/invites",
            json={"email": "viewer@meetflow.test", "role": "member"},
        )
        assert inv_res.status_code == 201
        assert ws_owner.post(f"/api/people/{person_id}/deactivate").status_code == 200

        # Global admin routes STAY 403 for global member!
        assert ws_owner.get("/api/users").status_code == 403
        assert ws_owner.get("/api/admin/audit-log").status_code == 403
        assert ws_owner.get("/api/admin/backup", headers={"X-Admin-Secret": "workspace-rbac-backup-secret"}).status_code == 403

    # Even a global ADMIN who is only a workspace MEMBER gets 403 on workspace-admin writes, while keeping READ access
    with authenticated_client(app, role="admin", email="global-admin-member@meetflow.test") as guest_admin:
        # Cross-workspace 404 before joining
        other_ws_id = "non-member-" + ws_id
        assert guest_admin.get("/api/trello/discovery", headers={"X-Workspace-Id": ws_id}).status_code == 404
        assert guest_admin.post(f"/api/workspaces/{other_ws_id}/invites", json={"email": "x@y.com", "role": "member"}).status_code == 404

        with closing(app.state.database.connect()) as conn:
            guest_id = conn.execute(
                "SELECT id FROM users WHERE email = 'global-admin-member@meetflow.test'"
            ).fetchone()["id"]
            with conn:
                conn.execute(
                    "INSERT INTO workspace_members (workspace_id, user_id, role, joined_at) VALUES (?, ?, 'member', '2026-01-01T00:00:00Z')",
                    (ws_id, guest_id),
                )

        headers = {"X-Workspace-Id": ws_id}
        # Members KEEP read access
        assert guest_admin.get("/api/people", headers=headers).status_code == 200
        assert guest_admin.get("/api/people/suggestions", headers=headers).status_code == 200
        assert guest_admin.get(f"/api/people/{person_id}", headers=headers).status_code == 200
        assert guest_admin.get(f"/api/digests/weekly?week_start={monday}", headers=headers).status_code == 200
        assert guest_admin.post(
            "/api/digests/weekly/preview",
            headers=headers,
            json={"week_start": monday, "person_id": person_id, "owner": "Neha"},
        ).status_code == 200
        assert guest_admin.get(f"/api/workspaces/{ws_id}/members").status_code == 200

        # Workspace member gets 403 on all workspace-admin actions
        assert guest_admin.get("/api/trello/discovery", headers=headers).status_code == 403
        assert guest_admin.put("/api/trello/config", headers=headers, json={"board_id": "b1", "list_id": "l1"}).status_code == 403
        assert guest_admin.get("/api/settings/slack", headers=headers).status_code == 403
        assert guest_admin.post("/api/settings/slack/test", headers=headers).status_code == 403
        assert guest_admin.post(
            "/api/digests/weekly/send",
            headers=headers,
            json={"week_start": monday, "person_id": person_id, "owner": "Neha", "confirm": True},
        ).status_code == 403
        assert guest_admin.post("/api/people", headers=headers, json={"display_name": "Blocked"}).status_code == 403
        assert guest_admin.patch(f"/api/people/{person_id}", headers=headers, json={"timezone": "UTC"}).status_code == 403
        assert guest_admin.post(f"/api/people/{person_id}/deactivate", headers=headers).status_code == 403
        assert guest_admin.post(f"/api/workspaces/{ws_id}/invites", json={"email": "z@y.com", "role": "member"}).status_code == 403
        assert guest_admin.delete(f"/api/workspaces/{ws_id}/invites/{inv_res.json()['id']}").status_code == 403


def test_workspace_member_deactivate_reactivate_reinvite_and_legacy_migration(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", "phase20-ws-member-secret")
    app = create_app(tmp_path / "ws_reactivate.db")

    with authenticated_client(app, role="admin", email="owner@meetflow.test") as owner_client:
        ws = owner_client.post("/api/workspaces", json={"name": "Alpha Team"}).json()
        ws_id = ws["id"]

        # Create a member user and add to Alpha Team
        with authenticated_client(app, role="member", email="member2@meetflow.test") as member_client:
            me = member_client.get("/api/auth/me").json()
            member_id = me["user"]["id"]

            # Add member via invite + accept or direct DB membership
            inv = owner_client.post(
                f"/api/workspaces/{ws_id}/invites",
                json={"email": "member2@meetflow.test", "role": "member"},
            )
            assert inv.status_code == 201
            with closing(app.state.database.connect()) as conn:
                with conn:
                    conn.execute(
                        "INSERT INTO workspace_members (workspace_id, user_id, role, status, joined_at) VALUES (?, ?, 'member', 'active', '2026-01-01T00:00:00Z')",
                        (ws_id, member_id),
                    )
                    conn.execute(
                        "UPDATE workspace_invites SET status = 'accepted' WHERE id = ?",
                        (inv.json()["id"],),
                    )

            # Member cannot deactivate/reactivate -> 403
            assert member_client.post(f"/api/workspaces/{ws_id}/members/{member_id}/deactivate").status_code == 403
            assert member_client.post(f"/api/workspaces/{ws_id}/members/{member_id}/reactivate").status_code == 403

            # Owner cannot deactivate self / last active owner -> 409
            owner_me = owner_client.get("/api/auth/me").json()
            assert owner_client.post(f"/api/workspaces/{ws_id}/members/{owner_me['user']['id']}/deactivate").status_code == 409

            # Cross-workspace 404
            assert owner_client.post(f"/api/workspaces/nonexistent-ws/members/{member_id}/deactivate").status_code == 404

            # Deactivate member -> loses workspace access (404), status is 'deactivated'
            deact = owner_client.post(f"/api/workspaces/{ws_id}/members/{member_id}/deactivate")
            assert deact.status_code == 200
            assert deact.json()["status"] == "deactivated"
            assert member_client.get("/api/meetings", headers={"X-Workspace-Id": ws_id}).status_code == 404

            listed_members = owner_client.get(f"/api/workspaces/{ws_id}/members").json()["members"]
            deactivated_entry = next(m for m in listed_members if m["user_id"] == member_id)
            assert deactivated_entry["status"] == "deactivated"

            # Reactivate member -> regains workspace access
            react = owner_client.post(f"/api/workspaces/{ws_id}/members/{member_id}/reactivate")
            assert react.status_code == 200
            assert react.json()["status"] == "active"
            assert member_client.get("/api/meetings", headers={"X-Workspace-Id": ws_id}).status_code == 200

            # Hard remove + re-invite via existing invite flow
            assert owner_client.delete(f"/api/workspaces/{ws_id}/members/{member_id}").status_code == 204
            reinvite = owner_client.post(
                f"/api/workspaces/{ws_id}/invites",
                json={"email": "member2@meetflow.test", "role": "member"},
            )
            assert reinvite.status_code == 201

        logs = owner_client.get("/api/admin/audit-log", headers={"X-Workspace-Id": ws_id}).json()
        actions = {entry["action"] for entry in logs}
        assert "workspace.member_deactivated" in actions
        assert "workspace.member_reactivated" in actions

    # Legacy workspace_members table without status column migrates cleanly
    legacy_path = tmp_path / "legacy_ws_status.db"
    conn = sqlite3.connect(legacy_path)
    conn.execute(
        "CREATE TABLE users (id TEXT PRIMARY KEY, email TEXT UNIQUE, display_name TEXT, role TEXT, active INTEGER DEFAULT 1, created_at TEXT)"
    )
    conn.execute(
        "CREATE TABLE workspaces (id TEXT PRIMARY KEY, name TEXT NOT NULL, created_by TEXT, is_default INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE workspace_members (workspace_id TEXT NOT NULL, user_id TEXT NOT NULL, role TEXT NOT NULL, joined_at TEXT NOT NULL, UNIQUE(workspace_id, user_id))"
    )
    conn.execute("INSERT INTO workspaces VALUES ('w1', 'Legacy', NULL, 1, '2026-01-01T00:00:00Z')")
    conn.execute("INSERT INTO workspace_members VALUES ('w1', 'u1', 'owner', '2026-01-01T00:00:00Z')")
    conn.commit()
    conn.close()

    legacy_db = SQLiteDatabase(legacy_path)
    legacy_db.initialize()
    with closing(legacy_db.connect()) as check_conn:
        row = check_conn.execute("SELECT status FROM workspace_members WHERE workspace_id='w1' AND user_id='u1'").fetchone()
        assert row["status"] == "active"

