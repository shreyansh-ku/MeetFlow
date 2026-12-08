from __future__ import annotations

import logging
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from joserfc import jwk, jwt

from app.db.database import SQLiteDatabase
from app.main import create_app
from app.services.auth_service import SESSION_COOKIE_NAME, hash_password
from app.services.google_oauth_service import OAUTH_STATE_COOKIE_NAME

TEST_CLIENT_ID = "test-google-client-id.apps.googleusercontent.com"
TEST_CLIENT_SECRET = "test-google-client-secret-value"
TEST_REDIRECT_URI = "http://localhost:8000/api/auth/google/callback"


def _make_rsa_key_and_jwks() -> tuple[jwk.RSAKey, dict]:
    rsa_key = jwk.RSAKey.generate_key(2048, parameters={"kid": "test-key-1", "use": "sig", "alg": "RS256"})
    public_jwk = rsa_key.as_dict(private=False)
    return rsa_key, {"keys": [public_jwk]}


def _sign_id_token(
    rsa_key: jwk.RSAKey,
    *,
    nonce: str,
    email: str = "alice@example.com",
    sub: str = "google-sub-123",
    aud: str = TEST_CLIENT_ID,
    iss: str = "https://accounts.google.com",
    exp_offset: int = 300,
    email_verified: bool = True,
    hd: str | None = None,
    name: str = "Alice Example",
    picture: str = "https://example.com/alice.png",
) -> str:
    claims = {
        "iss": iss,
        "aud": aud,
        "sub": sub,
        "email": email,
        "email_verified": email_verified,
        "nonce": nonce,
        "name": name,
        "picture": picture,
        "iat": int(time.time()),
        "exp": int(time.time()) + exp_offset,
    }
    if hd is not None:
        claims["hd"] = hd
    return jwt.encode({"alg": "RS256", "kid": "test-key-1"}, claims, rsa_key)


def _mock_google_token_client(id_token: str, *, include_tokens: bool = True) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://oauth2.googleapis.com/token"
        payload = {"id_token": id_token, "token_type": "Bearer", "expires_in": 3600}
        if include_tokens:
            payload["access_token"] = "fake-google-access-token-should-never-persist"
            payload["refresh_token"] = "fake-google-refresh-token-should-never-persist"
        return httpx.Response(200, json=payload)

    return httpx.Client(transport=httpx.MockTransport(handler))


def _configure_google_env(monkeypatch, *, allowed_emails: str = "", allowed_domain: str = "") -> None:
    monkeypatch.setenv("GOOGLE_CLIENT_ID", TEST_CLIENT_ID)
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", TEST_CLIENT_SECRET)
    monkeypatch.setenv("GOOGLE_REDIRECT_URI", TEST_REDIRECT_URI)
    monkeypatch.setenv("ALLOWED_EMAILS", allowed_emails)
    monkeypatch.setenv("GOOGLE_ALLOWED_DOMAIN", allowed_domain)


def _start_google_login(client: TestClient, *, next_path: str | None = None) -> tuple[str, str]:
    url = "/api/auth/google/login"
    if next_path is not None:
        url = f"{url}?next={next_path}"
    resp = client.get(url, follow_redirects=False)
    assert resp.status_code == 302
    location = resp.headers["location"]
    parsed = urlsplit(location)
    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == "https://accounts.google.com/o/oauth2/v2/auth"
    qs = parse_qs(parsed.query)
    assert qs["client_id"] == [TEST_CLIENT_ID]
    assert qs["redirect_uri"] == [TEST_REDIRECT_URI]
    assert qs["response_type"] == ["code"]
    assert qs["scope"] == ["openid email profile"]
    assert qs["code_challenge_method"] == ["S256"]
    assert "code_challenge" in qs and len(qs["code_challenge"][0]) >= 32
    set_cookie = resp.headers.get("set-cookie", "").lower()
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie
    return qs["state"][0], qs["nonce"][0]


def test_google_oauth_happy_path_links_sub_and_creates_session(tmp_path: Path, monkeypatch, caplog) -> None:
    _configure_google_env(monkeypatch)
    rsa_key, jwks_data = _make_rsa_key_and_jwks()
    app = create_app(tmp_path / "google_happy.db")

    with caplog.at_level(logging.INFO):
        with TestClient(app) as client:
            cfg = client.get("/api/auth/config")
            assert cfg.status_code == 200
            assert cfg.json()["google_enabled"] is True

            # Seed invited user without google_sub
            with closing(app.state.database.connect()) as conn:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO users (
                            id, email, display_name, role, password_hash, active, created_at, updated_at
                        ) VALUES ('u-alice', 'alice@example.com', 'Alice', 'member', '', 1, '2026-11-28T00:00:00+00:00', '2026-11-28T00:00:00+00:00')
                        """
                    )

            state, nonce = _start_google_login(client, next_path="/meetings")
            id_token = _sign_id_token(rsa_key, nonce=nonce, email="alice@example.com", sub="google-sub-alice")
            app.state.google_oauth_client = _mock_google_token_client(id_token)
            app.state.google_jwks_provider = lambda: jwks_data

            cb = client.get(f"/api/auth/google/callback?code=auth-code-1&state={state}", follow_redirects=False)
            assert cb.status_code == 302
            assert cb.headers["location"] == "/meetings"
            assert client.cookies.get(SESSION_COOKIE_NAME)

            me = client.get("/api/auth/me")
            assert me.status_code == 200
            assert me.json()["user"]["email"] == "alice@example.com"
            assert me.json()["user"]["role"] == "member"

            with closing(app.state.database.connect()) as conn:
                row = conn.execute("SELECT google_sub, name, picture_url FROM users WHERE id = 'u-alice'").fetchone()
                actions = [r["action"] for r in conn.execute("SELECT action FROM audit_log").fetchall()]
                session_dump = str([dict(r) for r in conn.execute("SELECT * FROM sessions").fetchall()])
            assert row["google_sub"] == "google-sub-alice"
            assert row["name"] == "Alice Example"
            assert "auth.google.success" in actions
            assert "fake-google-access-token" not in session_dump
            assert "fake-google-refresh-token" not in session_dump

    assert TEST_CLIENT_SECRET not in caplog.text
    assert "fake-google-access-token" not in caplog.text
    assert "fake-google-refresh-token" not in caplog.text


def test_production_bootstrap_admin_can_sign_in_with_google_without_password(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _configure_google_env(monkeypatch, allowed_emails="admin@example.com")
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("SESSION_SECRET", "production-session-secret-at-least-32-chars")
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://meetflow.example")
    monkeypatch.setenv("FRONTEND_URL", "https://meetflow.example")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", "Admin@Example.com")
    monkeypatch.delenv("BOOTSTRAP_ADMIN_PASSWORD", raising=False)
    rsa_key, jwks_data = _make_rsa_key_and_jwks()
    app = create_app(tmp_path / "google_bootstrap_admin.db")

    with TestClient(app, base_url="https://testserver") as client:
        assert client.get("/api/auth/config").json()["password_login_enabled"] is False
        state, nonce = _start_google_login(client, next_path="/meetings")
        app.state.google_oauth_client = _mock_google_token_client(
            _sign_id_token(
                rsa_key,
                nonce=nonce,
                email="admin@example.com",
                sub="google-sub-admin",
            )
        )
        app.state.google_jwks_provider = lambda: jwks_data

        callback = client.get(
            f"/api/auth/google/callback?code=auth-code-admin&state={state}",
            follow_redirects=False,
        )

        assert callback.status_code == 302
        assert callback.headers["location"] == "https://meetflow.example/meetings"
        assert client.get("/api/auth/me").json()["user"]["role"] == "admin"
        with closing(app.state.database.connect()) as conn:
            row = conn.execute(
                "SELECT role, auth_provider, google_sub FROM users WHERE email = ?",
                ("admin@example.com",),
            ).fetchone()
        assert tuple(row) == ("admin", "google", "google-sub-admin")


def test_google_oauth_state_mismatch_rejected_and_audited(tmp_path: Path, monkeypatch) -> None:
    _configure_google_env(monkeypatch)
    app = create_app(tmp_path / "state_err.db")

    with TestClient(app) as client:
        # Missing state cookie
        missing = client.get("/api/auth/google/callback?code=c1&state=wrong", follow_redirects=False)
        assert missing.status_code == 400

        # Mismatched state param
        _start_google_login(client)
        mismatch = client.get("/api/auth/google/callback?code=c1&state=tampered", follow_redirects=False)
        assert mismatch.status_code == 400

        with closing(app.state.database.connect()) as conn:
            actions = [r["action"] for r in conn.execute("SELECT action FROM audit_log").fetchall()]
        assert "auth.google.state_mismatch" in actions


@pytest.mark.parametrize(
    "case_name,token_kwargs,expected_status",
    [
        ("nonce_mismatch", {"nonce": "wrong-nonce"}, 401),
        ("wrong_audience", {"aud": "wrong-client-id"}, 401),
        ("wrong_issuer", {"iss": "https://evil.example.com"}, 401),
        ("expired_token", {"exp_offset": -60}, 401),
        ("email_unverified", {"email_verified": False}, 403),
    ],
)
def test_google_oauth_id_token_validation_failures(
    tmp_path: Path,
    monkeypatch,
    case_name: str,
    token_kwargs: dict,
    expected_status: int,
) -> None:
    _configure_google_env(monkeypatch)
    rsa_key, jwks_data = _make_rsa_key_and_jwks()
    app = create_app(tmp_path / f"{case_name}.db")

    with TestClient(app) as client:
        state, nonce = _start_google_login(client, next_path="/meetings")
        kwargs = {"nonce": nonce, **token_kwargs}
        id_token = _sign_id_token(rsa_key, **kwargs)
        app.state.google_oauth_client = _mock_google_token_client(id_token)
        app.state.google_jwks_provider = lambda: jwks_data

        cb = client.get(f"/api/auth/google/callback?code=c1&state={state}", follow_redirects=False)
        assert cb.status_code == expected_status

        with closing(app.state.database.connect()) as conn:
            actions = [r["action"] for r in conn.execute("SELECT action FROM audit_log").fetchall()]
        assert "auth.google.failed" in actions


def test_google_oauth_invite_only_and_allowed_emails(tmp_path: Path, monkeypatch) -> None:
    _configure_google_env(monkeypatch, allowed_emails="invited@example.com")
    rsa_key, jwks_data = _make_rsa_key_and_jwks()
    app = create_app(tmp_path / "invite.db")

    with TestClient(app) as client:
        # 1. Stranger -> 403 "Not invited"
        state1, nonce1 = _start_google_login(client)
        app.state.google_oauth_client = _mock_google_token_client(
            _sign_id_token(rsa_key, nonce=nonce1, email="stranger@example.com", sub="sub-stranger")
        )
        app.state.google_jwks_provider = lambda: jwks_data
        denied = client.get(f"/api/auth/google/callback?code=c1&state={state1}", follow_redirects=False)
        assert denied.status_code == 403
        assert denied.json()["detail"] == "Not invited"

        # 2. Email in ALLOWED_EMAILS -> auto-created as member
        state2, nonce2 = _start_google_login(client)
        app.state.google_oauth_client = _mock_google_token_client(
            _sign_id_token(rsa_key, nonce=nonce2, email="Invited@Example.com", sub="sub-invited")
        )
        allowed = client.get(f"/api/auth/google/callback?code=c2&state={state2}", follow_redirects=False)
        assert allowed.status_code == 302
        me = client.get("/api/auth/me").json()
        assert me["user"]["email"] == "invited@example.com"
        assert me["user"]["role"] == "member"
        assert me["user"]["auth_provider"] == "google"

        with closing(app.state.database.connect()) as conn:
            actions = [r["action"] for r in conn.execute("SELECT action FROM audit_log").fetchall()]
        assert "auth.google.not_invited" in actions


def test_google_oauth_domain_sub_mismatch_and_deactivated_user(tmp_path: Path, monkeypatch) -> None:
    _configure_google_env(monkeypatch, allowed_emails="bob@acme.com", allowed_domain="acme.com")
    rsa_key, jwks_data = _make_rsa_key_and_jwks()
    app = create_app(tmp_path / "domain_sub.db")

    with TestClient(app) as client:
        app.state.google_jwks_provider = lambda: jwks_data

        # Wrong domain
        s1, n1 = _start_google_login(client)
        app.state.google_oauth_client = _mock_google_token_client(
            _sign_id_token(rsa_key, nonce=n1, email="bob@acme.com", sub="sub-bob", hd="other.com")
        )
        assert client.get(f"/api/auth/google/callback?code=c1&state={s1}", follow_redirects=False).status_code == 403

        # Matching domain succeeds
        s2, n2 = _start_google_login(client)
        app.state.google_oauth_client = _mock_google_token_client(
            _sign_id_token(rsa_key, nonce=n2, email="bob@acme.com", sub="sub-bob", hd="acme.com")
        )
        assert client.get(f"/api/auth/google/callback?code=c2&state={s2}", follow_redirects=False).status_code == 302

        # Different sub for same email -> rejected
        s3, n3 = _start_google_login(client)
        app.state.google_oauth_client = _mock_google_token_client(
            _sign_id_token(rsa_key, nonce=n3, email="bob@acme.com", sub="sub-attacker", hd="acme.com")
        )
        assert client.get(f"/api/auth/google/callback?code=c3&state={s3}", follow_redirects=False).status_code == 403

        # Deactivated user -> rejected
        with closing(app.state.database.connect()) as conn:
            with conn:
                conn.execute("UPDATE users SET active = 0 WHERE email = 'bob@acme.com'")
        s4, n4 = _start_google_login(client)
        app.state.google_oauth_client = _mock_google_token_client(
            _sign_id_token(rsa_key, nonce=n4, email="bob@acme.com", sub="sub-bob", hd="acme.com")
        )
        assert client.get(f"/api/auth/google/callback?code=c4&state={s4}", follow_redirects=False).status_code == 403


@pytest.mark.parametrize(
    "bad_next",
    [
        "//evil.com",
        "/\\evil.com",
        "https://evil.com/path",
        "/%2f/evil.com",
        "/%5cevil.com",
        "javascript:alert(1)",
    ],
)
def test_google_oauth_rejects_open_redirects(tmp_path: Path, monkeypatch, bad_next: str) -> None:
    _configure_google_env(monkeypatch)
    app = create_app(tmp_path / "open_redirect.db")
    with TestClient(app) as client:
        res = client.get(f"/api/auth/google/login?next={bad_next}", follow_redirects=False)
        assert res.status_code == 400


def test_password_login_blocked_for_members_and_when_disabled(tmp_path: Path, monkeypatch) -> None:
    _configure_google_env(monkeypatch)
    monkeypatch.setenv("ALLOW_PASSWORD_LOGIN", "true")
    app = create_app(tmp_path / "pw_policy.db")

    with TestClient(app) as client:
        with closing(app.state.database.connect()) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO users (
                        id, email, display_name, role, password_hash, active, created_at, updated_at
                    ) VALUES
                        ('u-mem', 'mem@example.com', 'Member', 'member', ?, 1, '2026-11-28T00:00:00+00:00', '2026-11-28T00:00:00+00:00'),
                        ('u-adm', 'adm@example.com', 'Admin', 'admin', ?, 1, '2026-11-28T00:00:00+00:00', '2026-11-28T00:00:00+00:00')
                    """,
                    (hash_password("member-password-123"), hash_password("admin-password-1234")),
                )

        # Member cannot log in with password even when ALLOW_PASSWORD_LOGIN=true
        mem_res = client.post("/api/auth/login", json={"email": "mem@example.com", "password": "member-password-123"})
        assert mem_res.status_code == 403

        # Admin can log in when ALLOW_PASSWORD_LOGIN=true
        adm_res = client.post("/api/auth/login", json={"email": "adm@example.com", "password": "admin-password-1234"})
        assert adm_res.status_code == 200

        # When ALLOW_PASSWORD_LOGIN=false, admin password login is also blocked and /config reflects it
        monkeypatch.setenv("ALLOW_PASSWORD_LOGIN", "false")
        cfg = client.get("/api/auth/config").json()
        assert cfg == {"google_enabled": True, "password_login_enabled": False}
        blocked = client.post("/api/auth/login", json={"email": "adm@example.com", "password": "admin-password-1234"})
        assert blocked.status_code == 403


def test_production_startup_requires_google_vars_and_logs_safely(tmp_path: Path, monkeypatch, caplog) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("SESSION_SECRET", "prod-session-secret-key-at-least-32-chars")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", TEST_CLIENT_ID)
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("GOOGLE_REDIRECT_URI", raising=False)

    with pytest.raises(RuntimeError, match="GOOGLE_CLIENT_SECRET"):
        create_app(tmp_path / "prod_incomplete.db")

    # Startup log reports missing variable names only (never values)
    monkeypatch.setenv("ENVIRONMENT", "development")
    app = create_app(tmp_path / "dev_missing.db")
    with caplog.at_level(logging.INFO):
        with TestClient(app):
            pass
    assert "Google OAuth configured: no (missing: GOOGLE_CLIENT_SECRET, GOOGLE_REDIRECT_URI)" in caplog.text
    assert TEST_CLIENT_ID not in caplog.text


def test_legacy_users_migration_allows_multiple_null_subs_and_enforces_unique_nonnull(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_users_oauth.db"
    conn = sqlite3.connect(db_path)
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
        INSERT INTO users (id, email, display_name, role, password_hash, active, created_at, updated_at)
        VALUES
            ('u1', 'u1@example.com', 'U1', 'admin', 'h1', 1, '2026-11-28T00:00:00+00:00', '2026-11-28T00:00:00+00:00'),
            ('u2', 'u2@example.com', 'U2', 'member', 'h2', 1, '2026-11-28T00:00:00+00:00', '2026-11-28T00:00:00+00:00');
        """
    )
    conn.commit()
    conn.close()

    db = SQLiteDatabase(db_path)
    db.initialize()
    db.initialize()

    with closing(db.connect()) as check_conn:
        cols = {row["name"] for row in check_conn.execute("PRAGMA table_info(users)").fetchall()}
        assert {"google_sub", "auth_provider", "name", "picture_url"}.issubset(cols)
        rows = check_conn.execute("SELECT id, google_sub, auth_provider FROM users ORDER BY id").fetchall()
        assert len(rows) == 2
        assert rows[0]["google_sub"] is None
        assert rows[1]["google_sub"] is None

        # Non-null google_sub must be unique
        check_conn.execute("UPDATE users SET google_sub = 'sub-shared' WHERE id = 'u1'")
        with pytest.raises(sqlite3.IntegrityError):
            check_conn.execute("UPDATE users SET google_sub = 'sub-shared' WHERE id = 'u2'")


def test_google_oauth_failure_codes_logging_and_frontend_redirects(
    tmp_path: Path,
    monkeypatch,
    caplog,
) -> None:
    _configure_google_env(monkeypatch)
    monkeypatch.setenv("FRONTEND_URL", "http://localhost:5173")
    rsa_key, jwks_data = _make_rsa_key_and_jwks()
    app = create_app(tmp_path / "oauth_failure_codes.db")
    html_headers = {"Accept": "text/html,application/xhtml+xml"}

    with caplog.at_level(logging.WARNING):
        with TestClient(app) as client:
            app.state.google_jwks_provider = lambda: jwks_data

            # Check state cookie path covers /api/auth/google/callback and SameSite=Lax
            login_resp = client.get("/api/auth/google/login?next=/tasks", follow_redirects=False)
            assert login_resp.status_code == 302
            set_cookie = login_resp.headers.get("set-cookie", "").lower()
            assert "path=/api/auth/google" in set_cookie
            assert "samesite=lax" in set_cookie

            # 1. state_cookie_missing
            client.cookies.clear()
            r_missing = client.get(
                "/api/auth/google/callback?code=c1&state=abc",
                headers=html_headers,
                follow_redirects=False,
            )
            assert r_missing.status_code == 302
            assert r_missing.headers["location"] == "http://localhost:5173/login?error=state_cookie_missing"

            # 2. state_mismatch
            _start_google_login(client)
            r_mismatch = client.get(
                "/api/auth/google/callback?code=c1&state=wrong-state",
                headers=html_headers,
                follow_redirects=False,
            )
            assert r_mismatch.status_code == 302
            assert r_mismatch.headers["location"] == "http://localhost:5173/login?error=state_mismatch"

            # 3. token_exchange_failed (logs HTTP status + Google error code only, never secret)
            s_tok, _ = _start_google_login(client)
            app.state.google_oauth_client = httpx.Client(
                transport=httpx.MockTransport(
                    lambda req: httpx.Response(
                        400,
                        json={"error": "invalid_grant", "error_description": TEST_CLIENT_SECRET},
                    )
                )
            )
            r_tok = client.get(
                f"/api/auth/google/callback?code=c1&state={s_tok}",
                headers=html_headers,
                follow_redirects=False,
            )
            assert r_tok.status_code == 302
            assert r_tok.headers["location"] == "http://localhost:5173/login?error=token_exchange_failed"

            # 4. id_token_invalid (failing claim logged)
            s_aud, n_aud = _start_google_login(client)
            app.state.google_oauth_client = _mock_google_token_client(
                _sign_id_token(rsa_key, nonce=n_aud, aud="wrong-aud")
            )
            r_aud = client.get(
                f"/api/auth/google/callback?code=c1&state={s_aud}",
                headers=html_headers,
                follow_redirects=False,
            )
            assert r_aud.status_code == 302
            assert r_aud.headers["location"] == "http://localhost:5173/login?error=id_token_invalid"

            # 5. email_unverified
            s_unv, n_unv = _start_google_login(client)
            app.state.google_oauth_client = _mock_google_token_client(
                _sign_id_token(rsa_key, nonce=n_unv, email_verified=False)
            )
            r_unv = client.get(
                f"/api/auth/google/callback?code=c1&state={s_unv}",
                headers=html_headers,
                follow_redirects=False,
            )
            assert r_unv.status_code == 302
            assert r_unv.headers["location"] == "http://localhost:5173/login?error=email_unverified"

            # 6. not_invited
            s_inv, n_inv = _start_google_login(client)
            app.state.google_oauth_client = _mock_google_token_client(
                _sign_id_token(rsa_key, nonce=n_inv, email="stranger@example.com")
            )
            r_inv = client.get(
                f"/api/auth/google/callback?code=c1&state={s_inv}",
                headers=html_headers,
                follow_redirects=False,
            )
            assert r_inv.status_code == 302
            assert r_inv.headers["location"] == "http://localhost:5173/login?error=not_invited"

    assert "reason=state_cookie_missing" in caplog.text
    assert "reason=state_mismatch" in caplog.text
    assert "reason=token_exchange_failed http_status=400 google_error=invalid_grant" in caplog.text
    assert "reason=id_token_invalid failing_claim=aud" in caplog.text
    assert "reason=email_unverified" in caplog.text
    assert "reason=not_invited" in caplog.text
    assert TEST_CLIENT_SECRET not in caplog.text
    assert "fake-google-access-token" not in caplog.text


def test_google_oauth_deactivated_user_reactivation_preserves_sub_and_role(
    tmp_path: Path,
    monkeypatch,
) -> None:
    from app.tests.auth_helpers import authenticated_client

    _configure_google_env(monkeypatch, allowed_emails="oauth-member@meetflow.test")
    rsa_key, jwks = _make_rsa_key_and_jwks()
    app = create_app(tmp_path / "oauth_reactivate.db")
    app.state.google_jwks_provider = lambda: jwks

    with TestClient(app) as client:
        state, nonce = _start_google_login(client, next_path="/meetings")
        id_token = _sign_id_token(
            rsa_key,
            nonce=nonce,
            email="oauth-member@meetflow.test",
            sub="google-sub-reactivate-1",
            name="OAuth Member",
        )
        app.state.google_oauth_client = _mock_google_token_client(id_token)
        first_cb = client.get(
            f"/api/auth/google/callback?code=code-1&state={state}",
            follow_redirects=False,
        )
        assert first_cb.status_code in (302, 303, 307)
        assert "/meetings" in first_cb.headers["location"]

    with authenticated_client(app, role="admin", email="admin@meetflow.test") as admin_client:
        users = admin_client.get("/api/users").json()
        oauth_user = next(u for u in users if u["email"] == "oauth-member@meetflow.test")
        assert oauth_user["role"] == "member"
        assert admin_client.post(f"/api/users/{oauth_user['id']}/deactivate").status_code == 200

        # Deactivated Google user is rejected at callback
        with TestClient(app) as client:
            state2, nonce2 = _start_google_login(client)
            id_token2 = _sign_id_token(
                rsa_key,
                nonce=nonce2,
                email="oauth-member@meetflow.test",
                sub="google-sub-reactivate-1",
                name="OAuth Member",
            )
            app.state.google_oauth_client = _mock_google_token_client(id_token2)
            blocked_cb = client.get(
                f"/api/auth/google/callback?code=code-2&state={state2}",
                follow_redirects=False,
            )
            assert blocked_cb.status_code == 403

        # Reactivate and verify Google login succeeds while preserving google_sub and role
        react = admin_client.post(f"/api/users/{oauth_user['id']}/reactivate")
        assert react.status_code == 200
        assert react.json()["active"] is True
        assert react.json()["role"] == "member"

        with TestClient(app) as client:
            state3, nonce3 = _start_google_login(client, next_path="/meetings")
            id_token3 = _sign_id_token(
                rsa_key,
                nonce=nonce3,
                email="oauth-member@meetflow.test",
                sub="google-sub-reactivate-1",
                name="OAuth Member",
            )
            app.state.google_oauth_client = _mock_google_token_client(id_token3)
            ok_cb = client.get(
                f"/api/auth/google/callback?code=code-3&state={state3}",
                follow_redirects=False,
            )
            assert ok_cb.status_code in (302, 303, 307)
            assert "/meetings" in ok_cb.headers["location"]
            me = client.get("/api/auth/me").json()
            assert me["user"]["email"] == "oauth-member@meetflow.test"
            assert me["user"]["role"] == "member"

        with closing(app.state.database.connect()) as conn:
            row = conn.execute(
                "SELECT google_sub, role, active FROM users WHERE id = ?",
                (oauth_user["id"],),
            ).fetchone()
            assert row["google_sub"] == "google-sub-reactivate-1"
            assert row["role"] == "member"
            assert row["active"] == 1
