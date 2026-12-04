from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import secrets
from typing import Iterator
from uuid import uuid4

from fastapi.testclient import TestClient

from app.db.database import backfill_default_workspace
from app.services.auth_service import (
    SESSION_ABSOLUTE_EXPIRY,
    SESSION_COOKIE_NAME,
    compute_csrf_token,
    hash_password,
    hash_session_token,
)
from app.services.google_oauth_service import is_password_login_enabled

DEFAULT_TEST_PASSWORD = "meetflow-test-password-123"


@contextmanager
def authenticated_client(
    app,
    *,
    role: str = "admin",
    email: str | None = None,
    password: str = DEFAULT_TEST_PASSWORD,
    display_name: str = "Test User",
    **client_kwargs,
) -> Iterator[TestClient]:
    target_email = (email or f"test-{role}@meetflow.test").strip().casefold()
    with TestClient(app, **client_kwargs) as client:
        with closing(app.state.database.connect()) as conn:
            existing = conn.execute(
                "SELECT id FROM users WHERE email = ?",
                (target_email,),
            ).fetchone()
            if existing is None:
                user_id = str(uuid4())
                now_iso = datetime.now(timezone.utc).isoformat()
                auth_provider = "password" if role == "admin" else "google"
                pw_hash = hash_password(password) if role == "admin" else ""
                with conn:
                    conn.execute(
                        """
                        INSERT INTO users (
                            id, email, display_name, role, password_hash, auth_provider,
                            active, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
                        """,
                        (
                            user_id,
                            target_email,
                            display_name,
                            role,
                            pw_hash,
                            auth_provider,
                            now_iso,
                            now_iso,
                        ),
                    )
            else:
                user_id = existing["id"]

            if role == "admin":
                with conn:
                    backfill_default_workspace(conn)

            if role == "admin" and is_password_login_enabled():
                login_response = client.post(
                    "/api/auth/login",
                    json={"email": target_email, "password": password},
                )
                assert login_response.status_code == 200, login_response.text
                client.headers["X-CSRF-Token"] = login_response.json()["csrf_token"]
            else:
                now = datetime.now(timezone.utc)
                now_iso = now.isoformat()
                raw_token = secrets.token_urlsafe(32)
                token_hash = hash_session_token(raw_token)
                with conn:
                    from app.services.workspace_service import ensure_user_workspace_on_login

                    ensure_user_workspace_on_login(conn, user_id, target_email, display_name)
                    conn.execute(
                        """
                        INSERT INTO sessions (
                            id, user_id, token_hash, created_at, last_seen_at, expires_at, revoked_at
                        ) VALUES (?, ?, ?, ?, ?, ?, NULL)
                        """,
                        (
                            str(uuid4()),
                            user_id,
                            token_hash,
                            now_iso,
                            now_iso,
                            (now + SESSION_ABSOLUTE_EXPIRY).isoformat(),
                        ),
                    )
                csrf_token = compute_csrf_token(app.state.session_secret, token_hash)
                client.cookies.set(SESSION_COOKIE_NAME, raw_token)
                client.headers["X-CSRF-Token"] = csrf_token
        yield client
