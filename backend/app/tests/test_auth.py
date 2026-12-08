from __future__ import annotations

import hashlib
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.db.database import SQLiteDatabase
from app.main import create_app
from app.schemas.analysis import ActionItemExtraction, MeetingAnalysis
from app.services.slack_service import SlackDeliveryService
from app.services.trello_service import TrelloTaskSyncService
from app.tests.auth_helpers import DEFAULT_TEST_PASSWORD, authenticated_client


GLOBAL_ADMIN_ROUTES: set[tuple[str, str]] = {
    ("GET", "/api/users"),
    ("POST", "/api/users"),
    ("POST", "/api/users/{user_id}/deactivate"),
    ("POST", "/api/users/{user_id}/reset-password"),
    ("GET", "/api/admin/backup"),
    ("GET", "/api/admin/audit-log"),
}

WORKSPACE_ADMIN_ROUTES: set[tuple[str, str]] = {
    ("GET", "/api/trello/discovery"),
    ("PUT", "/api/trello/config"),
    ("GET", "/api/settings/slack"),
    ("POST", "/api/settings/slack/test"),
    ("POST", "/api/digests/weekly/send"),
    ("POST", "/api/people"),
    ("PATCH", "/api/people/{person_id}"),
    ("POST", "/api/people/{person_id}/deactivate"),
    ("POST", "/api/workspaces/{workspace_id}/invites"),
    ("DELETE", "/api/workspaces/{workspace_id}/invites/{invite_id}"),
    ("PATCH", "/api/workspaces/{workspace_id}/members/{user_id}"),
    ("DELETE", "/api/workspaces/{workspace_id}/members/{user_id}"),
}


def _concrete_path(path: str, workspace_id: str = "ws-dummy") -> str:
    return (
        path.replace("{meeting_id}", "m-dummy")
        .replace("{task_id}", "t-dummy")
        .replace("{comparison_id}", "c-dummy")
        .replace("{decision_id}", "d-dummy")
        .replace("{finding_id}", "f-dummy")
        .replace("{reminder_id}", "r-dummy")
        .replace("{person_id}", "p-dummy")
        .replace("{user_id}", "u-dummy")
        .replace("{workspace_id}", workspace_id)
        .replace("{invite_id}", "inv-dummy")
    )


def _iter_api_routes(app):
    def walk(routes, prefix: str = ""):
        for route in routes:
            if hasattr(route, "original_router"):
                sub_prefix = prefix + (getattr(route.include_context, "prefix", "") or "")
                yield from walk(route.original_router.routes, sub_prefix)
            elif isinstance(route, APIRoute):
                full_path = prefix + route.path
                if full_path.startswith("/api"):
                    for method in sorted(route.methods or ()):
                        if method in {"HEAD", "OPTIONS"}:
                            continue
                        yield method, full_path

    yield from walk(app.routes)


OPEN_API_ROUTES: set[tuple[str, str]] = {
    ("POST", "/api/auth/login"),
    ("GET", "/api/auth/config"),
    ("GET", "/api/auth/google/login"),
    ("GET", "/api/auth/google/callback"),
}


def test_route_enumeration_auth_csrf_and_admin_rbac(tmp_path: Path) -> None:
    app = create_app(tmp_path / "rbac.db")

    # 1. Public health works without auth; every /api route except explicit open routes returns 401
    with TestClient(app) as anon_client:
        health = anon_client.get("/health")
        assert health.status_code == 200

        discovered_routes = list(_iter_api_routes(app))
        assert len(discovered_routes) >= 25
        open_routes_found: set[tuple[str, str]] = set()
        for method, path in discovered_routes:
            res = anon_client.request(method, _concrete_path(path), follow_redirects=False)
            if (method, path) in OPEN_API_ROUTES:
                open_routes_found.add((method, path))
                assert res.status_code != 401
                continue
            if res.status_code != 401:
                open_routes_found.add((method, path))
            assert res.status_code == 401, f"Expected 401 for unauthenticated {method} {path}, got {res.status_code}"
        assert open_routes_found == OPEN_API_ROUTES

    # 2. Missing CSRF header on EVERY state-changing authenticated route -> 403
    with authenticated_client(app, role="admin") as admin_client:
        saved_csrf = admin_client.headers.pop("X-CSRF-Token")
        for method, path in _iter_api_routes(app):
            if method not in {"POST", "PUT", "PATCH", "DELETE"}:
                continue
            if (method, path) == ("POST", "/api/auth/login"):
                continue
            res = admin_client.request(method, _concrete_path(path))
            assert res.status_code == 403, f"Expected 403 for missing CSRF on {method} {path}, got {res.status_code}"
        admin_client.headers["X-CSRF-Token"] = saved_csrf

    # 3. Global member session receives 403 on EVERY global admin route (with valid CSRF)
    with authenticated_client(app, role="member") as member_client:
        for method, path in GLOBAL_ADMIN_ROUTES:
            res = member_client.request(method, _concrete_path(path))
            assert res.status_code == 403, f"Expected 403 for global member on {method} {path}, got {res.status_code}"

    # 4. Workspace member receives 403 on EVERY workspace-admin route (even with valid CSRF)
    with authenticated_client(app, role="admin", email="rbac-ws-owner@meetflow.test") as owner_client:
        ws_id = owner_client.post("/api/workspaces", json={"name": "Shared RBAC WS"}).json()["id"]
        with authenticated_client(app, role="member", email="rbac-ws-member@meetflow.test") as ws_member_client:
            with closing(app.state.database.connect()) as conn:
                ws_member_id = conn.execute(
                    "SELECT id FROM users WHERE email = 'rbac-ws-member@meetflow.test'"
                ).fetchone()["id"]
                with conn:
                    conn.execute(
                        "INSERT INTO workspace_members (workspace_id, user_id, role, joined_at) VALUES (?, ?, 'member', '2026-01-01T00:00:00Z')",
                        (ws_id, ws_member_id),
                    )
            ws_headers = {"X-Workspace-Id": ws_id}
            for method, path in WORKSPACE_ADMIN_ROUTES:
                res = ws_member_client.request(
                    method,
                    _concrete_path(path, workspace_id=ws_id),
                    headers=ws_headers,
                )
                assert res.status_code == 403, (
                    f"Expected 403 for workspace member on {method} {path}, got {res.status_code}"
                )


def test_production_startup_requires_session_secret_and_rejects_auth_disabled(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("SESSION_SECRET", raising=False)
    monkeypatch.delenv("AUTH_DISABLED", raising=False)
    with pytest.raises(RuntimeError, match="SESSION_SECRET"):
        create_app(tmp_path / "prod1.db")

    monkeypatch.setenv("SESSION_SECRET", "short")
    with pytest.raises(RuntimeError, match="SESSION_SECRET"):
        create_app(tmp_path / "prod2.db")

    monkeypatch.setenv("SESSION_SECRET", "1234567890123456789012345678901")
    with pytest.raises(RuntimeError, match="SESSION_SECRET"):
        create_app(tmp_path / "prod_short_secret.db")

    monkeypatch.setenv("SESSION_SECRET", "a-very-strong-production-secret-1234")
    monkeypatch.setenv("AUTH_DISABLED", "true")
    with pytest.raises(RuntimeError, match="AUTH_DISABLED"):
        create_app(tmp_path / "prod3.db")


def test_bootstrap_admin_only_when_empty_and_no_public_signup(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "bootstrap.db"
    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", "Owner@MeetFlow.test")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD", "initial-admin-secret-99")

    app1 = create_app(db_path)
    with TestClient(app1) as client:
        # No public signup route exists
        assert client.post("/api/auth/signup", json={}).status_code == 404
        assert client.post("/api/auth/register", json={}).status_code == 404

        login = client.post(
            "/api/auth/login",
            json={"email": "owner@meetflow.test", "password": "initial-admin-secret-99"},
        )
        assert login.status_code == 200
        body = login.json()
        assert body["user"]["email"] == "owner@meetflow.test"
        assert body["user"]["role"] == "admin"
        assert "password_hash" not in body["user"]
        assert "$argon2" not in login.text

        # Cookie attributes & SHA-256 hash stored (never raw token)
        set_cookie = login.headers.get("set-cookie", "")
        assert "HttpOnly" in set_cookie
        assert "samesite=lax" in set_cookie.lower()
        raw_token = client.cookies.get("meetflow_session")
        assert raw_token
        expected_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

        with closing(app1.state.database.connect()) as conn:
            user_row = conn.execute("SELECT password_hash FROM users").fetchone()
            session_row = conn.execute("SELECT token_hash FROM sessions").fetchone()
        assert user_row["password_hash"].startswith("$argon2id$")
        assert session_row["token_hash"] == expected_hash
        assert raw_token not in session_row["token_hash"]

    # Second startup with different bootstrap env does NOT create or overwrite users
    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", "second-admin@meetflow.test")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD", "another-secret-password-99")
    app2 = create_app(db_path)
    with TestClient(app2) as client2:
        with closing(app2.state.database.connect()) as conn:
            emails = [row[0] for row in conn.execute("SELECT email FROM users").fetchall()]
        assert emails == ["owner@meetflow.test"]
        assert client2.post(
            "/api/auth/login",
            json={"email": "second-admin@meetflow.test", "password": "another-secret-password-99"},
        ).status_code == 401


def test_production_cookie_sets_secure_flag(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("ALLOW_PASSWORD_LOGIN", "true")
    monkeypatch.setenv("SESSION_SECRET", "prod-session-secret-key-at-least-32-chars")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "production-client-id")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "production-client-secret")
    monkeypatch.setenv(
        "GOOGLE_REDIRECT_URI",
        "https://meetflow.example/api/auth/google/callback",
    )
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://meetflow.example")
    monkeypatch.setenv("FRONTEND_URL", "https://meetflow.example")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", "admin@meetflow.test")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD", "prod-admin-password-1234")

    app = create_app(tmp_path / "prod_cookie.db")
    with TestClient(app) as client:
        login = client.post(
            "/api/auth/login",
            json={"email": "admin@meetflow.test", "password": "prod-admin-password-1234"},
        )
        assert login.status_code == 200
        set_cookie = login.headers.get("set-cookie", "").lower()
        assert "httponly" in set_cookie
        assert "samesite=lax" in set_cookie
        assert "secure" in set_cookie


def test_session_idle_and_absolute_expiry_and_logout(tmp_path: Path) -> None:
    app = create_app(tmp_path / "expiry.db")
    with authenticated_client(app, role="member") as client:
        assert client.get("/api/auth/me").status_code == 200

        # 8h idle expiry
        stale_idle = (datetime.now(timezone.utc) - timedelta(hours=8, minutes=1)).isoformat()
        with closing(app.state.database.connect()) as conn:
            with conn:
                conn.execute("UPDATE sessions SET last_seen_at = ?", (stale_idle,))
        assert client.get("/api/auth/me").status_code == 401

    # 7d absolute expiry even when last_seen_at is fresh
    with authenticated_client(app, role="member", email="member2@meetflow.test") as client2:
        assert client2.get("/api/auth/me").status_code == 200
        expired_abs = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        with closing(app.state.database.connect()) as conn:
            with conn:
                conn.execute("UPDATE sessions SET expires_at = ?", (expired_abs,))
        assert client2.get("/api/auth/me").status_code == 401

    # Logout revokes session
    with authenticated_client(app, role="member", email="member3@meetflow.test") as client3:
        assert client3.post("/api/auth/logout").status_code == 200
        assert client3.get("/api/auth/me").status_code == 401


def test_login_lockout_after_five_failures_and_generic_messages(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ALLOW_PASSWORD_LOGIN", "true")
    app = create_app(tmp_path / "lockout.db")
    with authenticated_client(app, role="admin", email="target@meetflow.test") as _:
        pass

    with TestClient(app) as client:
        for _ in range(5):
            wrong = client.post(
                "/api/auth/login",
                json={"email": "target@meetflow.test", "password": "wrong-password-123"},
            )
            assert wrong.status_code == 401
            assert wrong.json()["detail"] == "Invalid email or password."

        # 6th attempt returns 429 even with the correct password
        locked = client.post(
            "/api/auth/login",
            json={"email": "target@meetflow.test", "password": DEFAULT_TEST_PASSWORD},
        )
        assert locked.status_code == 429
        assert "Invalid" not in locked.json()["detail"]
        assert "target@meetflow.test" not in locked.text


def test_users_crud_password_rules_change_deactivate_and_no_hashes(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ALLOW_PASSWORD_LOGIN", "true")
    app = create_app(tmp_path / "users.db")
    with authenticated_client(app, role="admin", email="boss@meetflow.test") as admin:
        # Password < 12 chars rejected
        short_pw = admin.post(
            "/api/users",
            json={
                "email": "bob@meetflow.test",
                "display_name": "Bob",
                "role": "admin",
                "password": "short123",
            },
        )
        assert short_pw.status_code == 422

        created = admin.post(
            "/api/users",
            json={
                "email": "Bob@MeetFlow.test",
                "display_name": "Bob",
                "role": "admin",
                "password": "bob-initial-password-123",
            },
        )
        assert created.status_code == 201
        bob_id = created.json()["id"]
        assert created.json()["email"] == "bob@meetflow.test"
        assert "$argon2" not in created.text
        assert "password_hash" not in created.text

        listed = admin.get("/api/users")
        assert listed.status_code == 200
        assert "$argon2" not in listed.text
        assert "password_hash" not in listed.text

    # Bob logs in, changes password, and cannot use old password
    with TestClient(app) as bob_client:
        login = bob_client.post(
            "/api/auth/login",
            json={"email": "bob@meetflow.test", "password": "bob-initial-password-123"},
        )
        assert login.status_code == 200
        bob_client.headers["X-CSRF-Token"] = login.json()["csrf_token"]

        assert (
            bob_client.post(
                "/api/auth/change-password",
                json={
                    "current_password": "wrong-password-123",
                    "new_password": "bob-new-password-456",
                },
            ).status_code
            == 401
        )
        assert (
            bob_client.post(
                "/api/auth/change-password",
                json={
                    "current_password": "bob-initial-password-123",
                    "new_password": "bob-new-password-456",
                },
            ).status_code
            == 200
        )

    # Admin resets Bob's password and deactivates Bob (revoking Bob's active session)
    with authenticated_client(app, role="admin", email="boss@meetflow.test") as admin:
        with TestClient(app) as bob_session:
            bob_login = bob_session.post(
                "/api/auth/login",
                json={"email": "bob@meetflow.test", "password": "bob-new-password-456"},
            )
            assert bob_login.status_code == 200
            assert bob_session.get("/api/auth/me").status_code == 200

            reset = admin.post(
                f"/api/users/{bob_id}/reset-password",
                json={"new_password": "admin-reset-password-789"},
            )
            assert reset.status_code == 200
            assert "$argon2" not in reset.text
            assert bob_session.get("/api/auth/me").status_code == 401

        deact = admin.post(f"/api/users/{bob_id}/deactivate")
        assert deact.status_code == 200
        assert deact.json()["active"] is False

        with TestClient(app) as bob_deactivated:
            assert (
                bob_deactivated.post(
                    "/api/auth/login",
                    json={"email": "bob@meetflow.test", "password": "admin-reset-password-789"},
                ).status_code
                == 401
            )


def test_audit_log_records_security_and_workflow_actions(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "audit.db"
    monkeypatch.setenv("ADMIN_SECRET", "audit-backup-secret")
    app = create_app(db_path)

    class FakeAnalysis:
        def analyze(self, **_):
            return MeetingAnalysis(
                summary="Summary",
                decisions=[],
                action_items=[
                    ActionItemExtraction(
                        description="Send audit report",
                        owner="Mina",
                        due_date=None,
                        due_date_text="December 4, 2026",
                        deadline_text="December 4, 2026",
                        deadline_certainty="explicit",
                        evidence_text="Mina: I will send audit report on December 4, 2026.",
                        confidence="high",
                        speaker_name="Mina",
                        speaker_attribution_status="identified",
                    )
                ],
            )

    class FakeDiscovery:
        def discover(self):
            return {
                "authenticated": True,
                "member": {"id": "m", "name": "User", "username": "u"},
                "workspaces": [
                    {
                        "id": "w1",
                        "name": "WS",
                        "boards": [{"id": "b1", "name": "Board", "lists": [{"id": "l1", "name": "Todo"}]}],
                    }
                ],
                "personal_boards": [],
            }

    app.state.analysis_service = FakeAnalysis()
    app.state.trello_discovery_service = FakeDiscovery()
    trello_client = MagicMock(spec=httpx.Client)
    trello_client.post.return_value = httpx.Response(
        200,
        json={"id": "card-99"},
        request=httpx.Request("POST", "https://api.trello.com/1/cards"),
    )
    app.state.trello_service = TrelloTaskSyncService(
        api_key="k",
        token="t",
        list_id="l1",
        client=trello_client,
    )
    slack_client = MagicMock(spec=httpx.Client)
    slack_resp = MagicMock()
    slack_resp.raise_for_status = MagicMock()
    slack_client.post.return_value = slack_resp
    app.state.slack_service = SlackDeliveryService(
        webhook_url="https://hooks.slack.com/services/T1/B1/S1",
        client=slack_client,
    )

    with authenticated_client(app, role="admin") as client:
        meeting = client.post(
            "/api/meetings",
            json={
                "title": "Audit sync",
                "meeting_date": "2026-11-28",
                "transcript": "Mina: I will send audit report on December 4, 2026.",
            },
        ).json()
        client.post(f"/api/meetings/{meeting['id']}/analyze")
        task_id = client.get(f"/api/meetings/{meeting['id']}/tasks").json()[0]["id"]
        assert client.post(f"/api/meetings/{meeting['id']}/tasks/{task_id}/approve").status_code == 200
        assert client.post(f"/api/tasks/{task_id}/sync-trello").status_code == 200
        assert client.put("/api/trello/config", json={"workspace_id": "w1", "board_id": "b1", "list_id": "l1"}).status_code == 200
        assert client.post("/api/settings/slack/test").status_code == 200
        assert client.post("/api/people", json={"display_name": "Mina", "aliases": []}).status_code == 201
        assert client.get("/api/admin/backup", headers={"X-Admin-Secret": "audit-backup-secret"}).status_code == 200

        logs = client.get("/api/admin/audit-log").json()

    actions = {entry["action"] for entry in logs}
    assert "auth.login.success" in actions
    assert "task.approved" in actions
    assert "trello.synced" in actions
    assert "settings.trello_updated" in actions
    assert "settings.slack_tested" in actions
    assert "people.created" in actions
    assert "admin.backup_downloaded" in actions


def test_legacy_db_migrates_auth_and_audit_tables_idempotently(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_auth.db"
    conn = sqlite3.connect(db_path)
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
    conn.commit()
    conn.close()

    db = SQLiteDatabase(db_path)
    db.initialize()
    db.initialize()

    with closing(db.connect()) as check_conn:
        tables = {
            row["name"]
            for row in check_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
    assert {"users", "sessions", "login_attempts", "audit_log"}.issubset(tables)


def test_user_deactivate_and_reactivate_flow(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", "phase20-user-reactivate-secret")
    app = create_app(tmp_path / "user_reactivate.db")

    with authenticated_client(app, role="admin", email="admin@meetflow.test") as admin_client:
        users = admin_client.get("/api/users").json()
        admin_user = next(u for u in users if u["email"] == "admin@meetflow.test")

        # Cannot deactivate self or last active admin
        assert admin_client.post(f"/api/users/{admin_user['id']}/deactivate").status_code == 409

        # Member cannot reactivate anyone
        with authenticated_client(app, role="member", email="member-guard@meetflow.test") as member_guard:
            assert member_guard.post(f"/api/users/{admin_user['id']}/reactivate").status_code == 403

        # Create a second admin user (password login enabled for admins) and log in to capture a session
        second_admin = admin_client.post(
            "/api/users",
            json={
                "email": "admin2@meetflow.test",
                "display_name": "Admin Two",
                "role": "admin",
                "password": "AdminTwoPass123456!",
            },
        )
        assert second_admin.status_code == 201
        second_admin_id = second_admin.json()["id"]

        with TestClient(app) as second_client:
            login_res = second_client.post(
                "/api/auth/login",
                json={"email": "admin2@meetflow.test", "password": "AdminTwoPass123456!"},
            )
            assert login_res.status_code == 200
            assert second_client.get("/api/auth/me").status_code == 200

            # Deactivate revokes active sessions and blocks login
            deact = admin_client.post(f"/api/users/{second_admin_id}/deactivate")
            assert deact.status_code == 200
            assert deact.json()["active"] is False
            assert second_client.get("/api/auth/me").status_code == 401
            assert (
                second_client.post(
                    "/api/auth/login",
                    json={"email": "admin2@meetflow.test", "password": "AdminTwoPass123456!"},
                ).status_code
                == 401
            )

            # Reactivate sets active=True, keeps old revoked sessions dead, and allows fresh login
            react = admin_client.post(f"/api/users/{second_admin_id}/reactivate")
            assert react.status_code == 200
            assert react.json()["active"] is True
            assert second_client.get("/api/auth/me").status_code == 401

            relogin = second_client.post(
                "/api/auth/login",
                json={"email": "admin2@meetflow.test", "password": "AdminTwoPass123456!"},
            )
            assert relogin.status_code == 200
            assert second_client.get("/api/auth/me").status_code == 200

        logs = admin_client.get("/api/admin/audit-log").json()
        actions = [entry["action"] for entry in logs]
        assert "user.deactivated" in actions
        assert "user.reactivated" in actions
