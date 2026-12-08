from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from typing import Iterable
from uuid import uuid4

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Depends, HTTPException, Request, Response

from app.schemas.auth import UserResponse
from app.security import is_production_environment
from app.services.audit_service import record_audit_event
from app.services.google_oauth_service import (
    is_google_oauth_enabled,
    is_password_login_enabled,
)

logger = logging.getLogger(__name__)

SESSION_COOKIE_NAME = "meetflow_session"
CSRF_COOKIE_NAME = "meetflow_csrf"
CSRF_HEADER_NAME = "x-csrf-token"

SESSION_IDLE_TIMEOUT = timedelta(hours=8)
SESSION_ABSOLUTE_EXPIRY = timedelta(days=7)
MAX_FAILED_LOGINS = 5
LOGIN_LOCKOUT_WINDOW = timedelta(minutes=15)
STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

_PASSWORD_HASHER = PasswordHasher(type=Type.ID)
_DUMMY_HASH = _PASSWORD_HASHER.hash("meetflow-dummy-timing-guard-password")


class InvalidCredentialsError(Exception):
    pass


class LoginLockedError(Exception):
    pass


class PasswordLoginDisabledError(Exception):
    pass


class MemberPasswordLoginBlockedError(Exception):
    pass


def _is_truthy(raw: str | None) -> bool:
    return (raw or "").strip().lower() in {"1", "true", "yes", "on"}


def validate_auth_startup_config() -> bytes:
    """Validate production auth invariants and return the session HMAC secret."""
    auth_disabled = _is_truthy(os.getenv("AUTH_DISABLED"))
    session_secret = (os.getenv("SESSION_SECRET") or "").strip()

    if is_production_environment():
        if auth_disabled:
            raise RuntimeError("Refusing to start in production with AUTH_DISABLED enabled.")
        if len(session_secret) < 32:
            raise RuntimeError(
                "Refusing to start in production without a SESSION_SECRET of at least 32 characters."
            )
        return session_secret.encode("utf-8")

    if session_secret:
        return session_secret.encode("utf-8")
    return secrets.token_bytes(32)


def hash_password(password: str) -> str:
    return _PASSWORD_HASHER.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _PASSWORD_HASHER.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False


def hash_session_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def compute_csrf_token(session_secret: bytes, token_hash: str) -> str:
    return hmac.new(session_secret, token_hash.encode("utf-8"), hashlib.sha256).hexdigest()


def row_to_user(row: sqlite3.Row) -> UserResponse:
    keys = set(row.keys())
    return UserResponse(
        id=row["id"],
        email=row["email"],
        display_name=row["display_name"],
        role=row["role"],
        active=bool(row["active"]),
        auth_provider=row["auth_provider"] if "auth_provider" in keys and row["auth_provider"] else "password",
        name=row["name"] if "name" in keys else None,
        picture_url=row["picture_url"] if "picture_url" in keys else None,
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def bootstrap_first_admin(connection: sqlite3.Connection) -> UserResponse | None:
    """Create the initial admin user from env vars ONLY when the users table is empty."""
    existing_count = connection.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()["cnt"]
    if existing_count > 0:
        return None

    email = (os.getenv("BOOTSTRAP_ADMIN_EMAIL") or "").strip().casefold()
    password = os.getenv("BOOTSTRAP_ADMIN_PASSWORD") or ""
    if not email:
        return None
    google_enabled = is_google_oauth_enabled()
    if not password and not google_enabled:
        return None
    if password and (len(password) < 12 or not password.strip()):
        raise ValueError("BOOTSTRAP_ADMIN_PASSWORD must be at least 12 characters long.")

    display_name = (os.getenv("BOOTSTRAP_ADMIN_NAME") or "Administrator").strip() or "Administrator"
    user_id = str(uuid4())
    now_iso = datetime.now(timezone.utc).isoformat()
    password_hash = hash_password(password or secrets.token_urlsafe(48))
    auth_provider = "google" if google_enabled and not password else "password"

    with connection:
        connection.execute(
            """
            INSERT INTO users (
                id, email, display_name, role, password_hash, auth_provider,
                active, created_at, updated_at
            ) VALUES (?, ?, ?, 'admin', ?, ?, 1, ?, ?)
            """,
            (user_id, email, display_name, password_hash, auth_provider, now_iso, now_iso),
        )
        record_audit_event(
            connection,
            action="user.bootstrap_admin",
            user_id=user_id,
            user_email=email,
            target_type="user",
            target_id=user_id,
            details={"role": "admin"},
        )
        from app.db.database import backfill_default_workspace

        backfill_default_workspace(connection)
    row = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return row_to_user(row)


def _recent_failed_attempts(
    connection: sqlite3.Connection,
    *,
    email: str,
    now: datetime,
) -> int:
    window_start = (now - LOGIN_LOCKOUT_WINDOW).isoformat()
    last_success = connection.execute(
        """
        SELECT MAX(attempted_at) AS ts
        FROM login_attempts
        WHERE email = ? AND succeeded = 1 AND attempted_at >= ?
        """,
        (email, window_start),
    ).fetchone()
    cutoff = max(window_start, last_success["ts"]) if last_success and last_success["ts"] else window_start
    row = connection.execute(
        """
        SELECT COUNT(*) AS cnt
        FROM login_attempts
        WHERE email = ? AND succeeded = 0 AND attempted_at >= ?
        """,
        (email, cutoff),
    ).fetchone()
    return int(row["cnt"])


def create_session_for_user(
    connection: sqlite3.Connection,
    *,
    user_row: sqlite3.Row,
    ip_address: str,
    session_secret: bytes,
    audit_action: str = "auth.login.success",
) -> tuple[UserResponse, str, str]:
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    raw_token = secrets.token_urlsafe(32)
    token_hash = hash_session_token(raw_token)
    session_id = str(uuid4())
    expires_at = (now + SESSION_ABSOLUTE_EXPIRY).isoformat()

    with connection:
        from app.services.workspace_service import ensure_user_workspace_on_login

        ensure_user_workspace_on_login(
            connection,
            user_row["id"],
            user_row["email"],
            user_row["display_name"],
        )
        connection.execute(
            """
            INSERT INTO sessions (
                id, user_id, token_hash, created_at, last_seen_at, expires_at, revoked_at
            ) VALUES (?, ?, ?, ?, ?, ?, NULL)
            """,
            (session_id, user_row["id"], token_hash, now_iso, now_iso, expires_at),
        )
        record_audit_event(
            connection,
            action=audit_action,
            user_id=user_row["id"],
            user_email=user_row["email"],
            target_type="session",
            target_id=session_id,
            ip_address=ip_address,
        )

    refreshed = connection.execute("SELECT * FROM users WHERE id = ?", (user_row["id"],)).fetchone()
    csrf_token = compute_csrf_token(session_secret, token_hash)
    return row_to_user(refreshed), raw_token, csrf_token


def authenticate_user(
    connection: sqlite3.Connection,
    *,
    email: str,
    password: str,
    ip_address: str,
    session_secret: bytes,
) -> tuple[UserResponse, str, str]:
    if not is_password_login_enabled():
        raise PasswordLoginDisabledError("Password login is disabled.")

    normalized_email = email.strip().casefold()
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()

    if _recent_failed_attempts(connection, email=normalized_email, now=now) >= MAX_FAILED_LOGINS:
        with connection:
            record_audit_event(
                connection,
                action="auth.login.locked",
                user_email=normalized_email,
                target_type="session",
                ip_address=ip_address,
                details={"reason": "too_many_failed_attempts"},
            )
        raise LoginLockedError("Too many failed login attempts. Please try again later.")

    user_row = connection.execute(
        "SELECT * FROM users WHERE email = ?",
        (normalized_email,),
    ).fetchone()

    password_ok = False
    if user_row is not None and user_row["password_hash"]:
        password_ok = verify_password(user_row["password_hash"], password)
    else:
        verify_password(_DUMMY_HASH, password)

    if user_row is None or not bool(user_row["active"]) or not password_ok:
        with connection:
            connection.execute(
                """
                INSERT INTO login_attempts (email, ip_address, succeeded, attempted_at)
                VALUES (?, ?, 0, ?)
                """,
                (normalized_email, ip_address, now_iso),
            )
            record_audit_event(
                connection,
                action="auth.login.failed",
                user_id=user_row["id"] if user_row else None,
                user_email=normalized_email,
                target_type="session",
                ip_address=ip_address,
            )
        raise InvalidCredentialsError("Invalid email or password.")

    if user_row["role"] != "admin":
        with connection:
            record_audit_event(
                connection,
                action="auth.login.failed",
                user_id=user_row["id"],
                user_email=user_row["email"],
                target_type="session",
                ip_address=ip_address,
                details={"reason": "member_password_login_blocked"},
            )
        raise MemberPasswordLoginBlockedError("Members must sign in with Google.")

    with connection:
        if _PASSWORD_HASHER.check_needs_rehash(user_row["password_hash"]):
            connection.execute(
                "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
                (hash_password(password), now_iso, user_row["id"]),
            )
        connection.execute(
            """
            INSERT INTO login_attempts (email, ip_address, succeeded, attempted_at)
            VALUES (?, ?, 1, ?)
            """,
            (normalized_email, ip_address, now_iso),
        )

    return create_session_for_user(
        connection,
        user_row=user_row,
        ip_address=ip_address,
        session_secret=session_secret,
        audit_action="auth.login.success",
    )


def set_session_cookies(response: Response, *, raw_token: str, csrf_token: str) -> None:
    secure = is_production_environment()
    max_age = int(SESSION_ABSOLUTE_EXPIRY.total_seconds())
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
        max_age=max_age,
    )
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        httponly=False,
        samesite="lax",
        secure=secure,
        path="/",
        max_age=max_age,
    )


def clear_session_cookies(response: Response) -> None:
    secure = is_production_environment()
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=secure,
    )
    response.delete_cookie(
        key=CSRF_COOKIE_NAME,
        path="/",
        httponly=False,
        samesite="lax",
        secure=secure,
    )


def revoke_session(connection: sqlite3.Connection, session_id: str, *, now_iso: str | None = None) -> None:
    timestamp = now_iso or datetime.now(timezone.utc).isoformat()
    connection.execute(
        "UPDATE sessions SET revoked_at = COALESCE(revoked_at, ?) WHERE id = ?",
        (timestamp, session_id),
    )


def revoke_user_sessions(
    connection: sqlite3.Connection,
    user_id: str,
    *,
    except_session_id: str | None = None,
    now_iso: str | None = None,
) -> None:
    timestamp = now_iso or datetime.now(timezone.utc).isoformat()
    if except_session_id:
        connection.execute(
            """
            UPDATE sessions
            SET revoked_at = COALESCE(revoked_at, ?)
            WHERE user_id = ? AND id != ? AND revoked_at IS NULL
            """,
            (timestamp, user_id, except_session_id),
        )
    else:
        connection.execute(
            """
            UPDATE sessions
            SET revoked_at = COALESCE(revoked_at, ?)
            WHERE user_id = ? AND revoked_at IS NULL
            """,
            (timestamp, user_id),
        )


def require_user(request: Request) -> UserResponse:
    """Authenticate cookie session, enforce idle/absolute expiry, and check CSRF on writes."""
    raw_token = request.cookies.get(SESSION_COOKIE_NAME)
    if not raw_token:
        raise HTTPException(status_code=401, detail="Authentication required.")

    token_hash = hash_session_token(raw_token)
    database = request.app.state.database
    session_secret: bytes = request.app.state.session_secret
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()

    with closing(database.connect()) as connection:
        row = connection.execute(
            """
            SELECT s.id AS session_id, s.last_seen_at, s.expires_at, s.revoked_at,
                   u.id, u.email, u.display_name, u.role, u.active,
                   u.auth_provider, u.name, u.picture_url, u.created_at, u.updated_at
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ?
            """,
            (token_hash,),
        ).fetchone()

        if row is None or row["revoked_at"] is not None or not bool(row["active"]):
            raise HTTPException(status_code=401, detail="Authentication required.")

        expires_at = datetime.fromisoformat(row["expires_at"])
        last_seen_at = datetime.fromisoformat(row["last_seen_at"])
        if now >= expires_at or (now - last_seen_at) >= SESSION_IDLE_TIMEOUT:
            with connection:
                revoke_session(connection, row["session_id"], now_iso=now_iso)
            raise HTTPException(status_code=401, detail="Session expired.")

        with connection:
            connection.execute(
                "UPDATE sessions SET last_seen_at = ? WHERE id = ?",
                (now_iso, row["session_id"]),
            )

        user = row_to_user(row)

    expected_csrf = compute_csrf_token(session_secret, token_hash)
    if request.method.upper() in STATE_CHANGING_METHODS:
        csrf_header = request.headers.get(CSRF_HEADER_NAME, "")
        if not csrf_header or not hmac.compare_digest(csrf_header, expected_csrf):
            raise HTTPException(status_code=403, detail="Missing or invalid CSRF token.")

    request.state.current_user = user
    request.state.session_id = row["session_id"]
    request.state.csrf_token = expected_csrf
    return user


def require_admin(user: UserResponse = Depends(require_user)) -> UserResponse:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Administrator access required.")
    return user


def list_users(connection: sqlite3.Connection) -> list[UserResponse]:
    rows = connection.execute(
        "SELECT * FROM users ORDER BY created_at ASC, email ASC"
    ).fetchall()
    return [row_to_user(row) for row in rows]
