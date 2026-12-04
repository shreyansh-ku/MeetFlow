from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import unquote, urlencode, urlsplit
from uuid import uuid4

import httpx
from fastapi import Response
from joserfc import jwk, jwt
from joserfc.errors import JoseError
from joserfc.jwt import JWTClaimsRegistry

from app.security import is_production_environment, redact_secrets
from app.services.audit_service import record_audit_event

logger = logging.getLogger(__name__)

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = frozenset({"https://accounts.google.com", "accounts.google.com"})
GOOGLE_SCOPES = "openid email profile"

OAUTH_STATE_COOKIE_NAME = "meetflow_oauth_state"
OAUTH_STATE_TTL_SECONDS = 600  # 10 minutes
JWKS_CACHE_TTL_SECONDS = 300

_jwks_cache: dict[str, Any] = {"expires_at": 0.0, "data": None}


class GoogleOAuthError(Exception):
    def __init__(
        self,
        message: str,
        *,
        status_code: int = 401,
        audit_action: str = "auth.google.failed",
        error_code: str = "oauth_failed",
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.audit_action = audit_action
        self.error_code = error_code


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(encoded + padding)


def is_password_login_enabled() -> bool:
    raw = os.getenv("ALLOW_PASSWORD_LOGIN")
    if raw is None or not raw.strip():
        return not is_production_environment()
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def google_oauth_missing_vars() -> list[str]:
    required = ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REDIRECT_URI")
    return [name for name in required if not (os.getenv(name) or "").strip()]


def is_google_oauth_enabled() -> bool:
    return len(google_oauth_missing_vars()) == 0


def validate_google_startup_config() -> None:
    """In production, refuse to start with partial Google OAuth configuration."""
    any_google_var = any(
        bool((os.getenv(name) or "").strip())
        for name in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REDIRECT_URI")
    )
    if not is_production_environment() or not any_google_var:
        return
    missing = google_oauth_missing_vars()
    if missing:
        raise RuntimeError(
            f"Refusing to start in production with incomplete Google OAuth configuration; missing: {', '.join(missing)}"
        )


def log_google_oauth_startup_status() -> None:
    """Emit a safe startup log without ever printing credential values."""
    missing = google_oauth_missing_vars()
    if not missing:
        logger.info("Google OAuth configured: yes")
    else:
        logger.info("Google OAuth configured: no (missing: %s)", ", ".join(missing))


def allowed_emails_from_env() -> set[str]:
    raw = os.getenv("ALLOWED_EMAILS") or ""
    return {
        item.strip().casefold()
        for item in raw.split(",")
        if item.strip()
    }


def validate_safe_next_path(raw_next: str | None) -> str:
    if raw_next is None or raw_next == "":
        return "/"
    decoded = unquote(raw_next)
    for candidate in (raw_next, decoded):
        if any(ch in candidate for ch in ("\\", "\r", "\n", "\x00")):
            raise GoogleOAuthError("Invalid redirect path.", status_code=400)
        if not candidate.startswith("/") or candidate.startswith("//"):
            raise GoogleOAuthError("Invalid redirect path.", status_code=400)
        parsed = urlsplit(candidate)
        if parsed.scheme or parsed.netloc:
            raise GoogleOAuthError("Invalid redirect path.", status_code=400)
    return raw_next


def build_pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = _b64url_encode(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def sign_oauth_state(
    *,
    session_secret: bytes,
    state: str,
    nonce: str,
    code_verifier: str,
    next_path: str,
) -> str:
    payload = {
        "state": state,
        "nonce": nonce,
        "code_verifier": code_verifier,
        "next": next_path,
        "exp": int(time.time()) + OAUTH_STATE_TTL_SECONDS,
    }
    encoded = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = _b64url_encode(hmac.new(session_secret, encoded.encode("ascii"), hashlib.sha256).digest())
    return f"{encoded}.{sig}"


def verify_oauth_state(cookie_value: str | None, *, session_secret: bytes) -> dict[str, Any]:
    if not cookie_value:
        logger.warning("Google OAuth callback failed reason=state_cookie_missing")
        raise GoogleOAuthError(
            "Missing OAuth state cookie.",
            status_code=400,
            audit_action="auth.google.state_mismatch",
            error_code="state_cookie_missing",
        )
    if "." not in cookie_value:
        logger.warning("Google OAuth callback failed reason=state_mismatch detail=malformed_cookie")
        raise GoogleOAuthError(
            "Invalid or expired OAuth state.",
            status_code=400,
            audit_action="auth.google.state_mismatch",
            error_code="state_mismatch",
        )
    encoded, _, sig = cookie_value.partition(".")
    expected_sig = _b64url_encode(hmac.new(session_secret, encoded.encode("ascii"), hashlib.sha256).digest())
    if not hmac.compare_digest(sig, expected_sig):
        logger.warning("Google OAuth callback failed reason=state_mismatch detail=bad_signature")
        raise GoogleOAuthError(
            "Invalid or expired OAuth state.",
            status_code=400,
            audit_action="auth.google.state_mismatch",
            error_code="state_mismatch",
        )
    try:
        payload = json.loads(_b64url_decode(encoded).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as error:
        logger.warning("Google OAuth callback failed reason=state_mismatch detail=invalid_payload")
        raise GoogleOAuthError(
            "Invalid or expired OAuth state.",
            status_code=400,
            audit_action="auth.google.state_mismatch",
            error_code="state_mismatch",
        ) from error
    if not isinstance(payload, dict) or int(payload.get("exp", 0)) < int(time.time()):
        logger.warning("Google OAuth callback failed reason=state_mismatch detail=expired")
        raise GoogleOAuthError(
            "Invalid or expired OAuth state.",
            status_code=400,
            audit_action="auth.google.state_mismatch",
            error_code="state_mismatch",
        )
    return payload


def set_oauth_state_cookie(response: Response, value: str) -> None:
    response.set_cookie(
        key=OAUTH_STATE_COOKIE_NAME,
        value=value,
        httponly=True,
        samesite="lax",
        secure=is_production_environment(),
        path="/api/auth/google",
        max_age=OAUTH_STATE_TTL_SECONDS,
    )


def clear_oauth_state_cookie(response: Response) -> None:
    response.delete_cookie(
        key=OAUTH_STATE_COOKIE_NAME,
        path="/api/auth/google",
        httponly=True,
        samesite="lax",
        secure=is_production_environment(),
    )


def build_google_authorize_url(
    *,
    client_id: str,
    redirect_uri: str,
    state: str,
    nonce: str,
    code_challenge: str,
    allowed_domain: str | None = None,
) -> str:
    params: dict[str, str] = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": GOOGLE_SCOPES,
        "state": state,
        "nonce": nonce,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    if allowed_domain:
        params["hd"] = allowed_domain
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


def _safe_google_error_code(response: httpx.Response | None) -> str:
    if response is None:
        return "network_error"
    try:
        payload = response.json()
        if isinstance(payload, dict) and isinstance(payload.get("error"), str):
            raw = payload["error"].strip()
            if raw and len(raw) <= 64 and raw.replace("_", "").replace("-", "").isalnum():
                return raw
    except ValueError:
        pass
    return "unknown"


def exchange_code_for_id_token(
    *,
    code: str,
    code_verifier: str,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    http_client: httpx.Client | None = None,
) -> str:
    own_client = http_client is None
    client = http_client or httpx.Client(timeout=15)
    try:
        resp = client.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
                "code_verifier": code_verifier,
            },
        )
        if resp.status_code >= 400:
            google_error = _safe_google_error_code(resp)
            logger.warning(
                "Google OAuth callback failed reason=token_exchange_failed http_status=%s google_error=%s",
                resp.status_code,
                google_error,
            )
            raise GoogleOAuthError(
                "Google authentication failed.",
                status_code=401,
                error_code="token_exchange_failed",
            )
        body = resp.json()
    except GoogleOAuthError:
        raise
    except httpx.HTTPError as error:
        status_code = getattr(getattr(error, "response", None), "status_code", None)
        google_error = _safe_google_error_code(getattr(error, "response", None))
        logger.warning(
            "Google OAuth callback failed reason=token_exchange_failed http_status=%s google_error=%s",
            status_code,
            google_error,
        )
        raise GoogleOAuthError(
            "Google authentication failed.",
            status_code=401,
            error_code="token_exchange_failed",
        ) from error
    except ValueError as error:
        logger.warning("Google OAuth callback failed reason=token_exchange_failed http_status=200 google_error=invalid_json")
        raise GoogleOAuthError(
            "Google authentication failed.",
            status_code=401,
            error_code="token_exchange_failed",
        ) from error
    finally:
        if own_client:
            client.close()

    id_token = body.get("id_token") if isinstance(body, dict) else None
    if not isinstance(id_token, str) or not id_token:
        logger.warning("Google OAuth callback failed reason=token_exchange_failed http_status=200 google_error=missing_id_token")
        raise GoogleOAuthError(
            "Google authentication failed.",
            status_code=401,
            error_code="token_exchange_failed",
        )
    return id_token


def fetch_google_jwks(
    *,
    http_client: httpx.Client | None = None,
    jwks_provider: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if jwks_provider is not None:
        return jwks_provider()

    now = time.monotonic()
    if _jwks_cache["data"] is not None and now < _jwks_cache["expires_at"]:
        return _jwks_cache["data"]

    own_client = http_client is None
    client = http_client or httpx.Client(timeout=15)
    try:
        resp = client.get(GOOGLE_JWKS_URL)
        resp.raise_for_status()
        data = resp.json()
    except (httpx.HTTPError, ValueError) as error:
        raise GoogleOAuthError("Could not verify Google sign-in.") from error
    finally:
        if own_client:
            client.close()

    if not isinstance(data, dict) or not isinstance(data.get("keys"), list):
        raise GoogleOAuthError("Could not verify Google sign-in.")
    _jwks_cache["data"] = data
    _jwks_cache["expires_at"] = now + JWKS_CACHE_TTL_SECONDS
    return data


def verify_google_id_token(
    id_token: str,
    *,
    client_id: str,
    expected_nonce: str,
    jwks_data: dict[str, Any],
    allowed_domain: str | None = None,
) -> dict[str, Any]:
    try:
        key_set = jwk.KeySet.import_key_set(jwks_data)
        decoded = jwt.decode(id_token, key_set, algorithms=["RS256"])
        claims = dict(decoded.claims)
    except (JoseError, ValueError, TypeError) as error:
        logger.warning("Google OAuth callback failed reason=id_token_invalid failing_claim=signature")
        raise GoogleOAuthError(
            "Google ID token verification failed.",
            error_code="id_token_invalid",
        ) from error

    try:
        JWTClaimsRegistry(aud={"essential": True, "value": client_id}).validate({"aud": claims.get("aud")})
    except (JoseError, ValueError, TypeError) as error:
        logger.warning("Google OAuth callback failed reason=id_token_invalid failing_claim=aud")
        raise GoogleOAuthError(
            "Google ID token verification failed.",
            error_code="id_token_invalid",
        ) from error

    try:
        JWTClaimsRegistry(exp={"essential": True}).validate({"exp": claims.get("exp")})
    except (JoseError, ValueError, TypeError) as error:
        logger.warning("Google OAuth callback failed reason=id_token_invalid failing_claim=exp")
        raise GoogleOAuthError(
            "Google ID token verification failed.",
            error_code="id_token_invalid",
        ) from error

    if claims.get("iss") not in GOOGLE_ISSUERS:
        logger.warning("Google OAuth callback failed reason=id_token_invalid failing_claim=iss")
        raise GoogleOAuthError(
            "Google ID token issuer is invalid.",
            error_code="id_token_invalid",
        )

    token_nonce = claims.get("nonce")
    if not isinstance(token_nonce, str) or not hmac.compare_digest(token_nonce, expected_nonce):
        logger.warning("Google OAuth callback failed reason=id_token_invalid failing_claim=nonce")
        raise GoogleOAuthError(
            "Google ID token nonce mismatch.",
            error_code="id_token_invalid",
        )

    if claims.get("email_verified") is not True:
        logger.warning("Google OAuth callback failed reason=email_unverified")
        raise GoogleOAuthError(
            "Google email address is not verified.",
            status_code=403,
            error_code="email_unverified",
        )

    email = claims.get("email")
    sub = claims.get("sub")
    if not isinstance(email, str) or not email.strip():
        logger.warning("Google OAuth callback failed reason=id_token_invalid failing_claim=email")
        raise GoogleOAuthError("Google ID token missing identity claims.", error_code="id_token_invalid")
    if not isinstance(sub, str) or not sub.strip():
        logger.warning("Google OAuth callback failed reason=id_token_invalid failing_claim=sub")
        raise GoogleOAuthError("Google ID token missing identity claims.", error_code="id_token_invalid")

    if allowed_domain:
        hd = claims.get("hd")
        if not isinstance(hd, str) or hd.strip().casefold() != allowed_domain.strip().casefold():
            logger.warning("Google OAuth callback failed reason=id_token_invalid failing_claim=hd")
            raise GoogleOAuthError(
                "Google workspace domain is not allowed.",
                status_code=403,
                error_code="id_token_invalid",
            )

    return claims


def resolve_or_create_google_user(
    connection: sqlite3.Connection,
    *,
    claims: dict[str, Any],
    ip_address: str,
) -> sqlite3.Row:
    email_norm = str(claims["email"]).strip().casefold()
    sub = str(claims["sub"]).strip()
    name = str(claims.get("name")).strip() if claims.get("name") else None
    picture_url = str(claims.get("picture")).strip() if claims.get("picture") else None
    now_iso = datetime.now(timezone.utc).isoformat()

    by_sub = connection.execute(
        "SELECT * FROM users WHERE google_sub = ?",
        (sub,),
    ).fetchone()
    if by_sub is not None:
        if not bool(by_sub["active"]):
            with connection:
                record_audit_event(
                    connection,
                    action="auth.google.failed",
                    user_id=by_sub["id"],
                    user_email=by_sub["email"],
                    target_type="user",
                    target_id=by_sub["id"],
                    details={"reason": "user_deactivated"},
                    ip_address=ip_address,
                )
            raise GoogleOAuthError("Not invited", status_code=403)

        with connection:
            connection.execute(
                "UPDATE users SET name = COALESCE(?, name), picture_url = COALESCE(?, picture_url), updated_at = ? WHERE id = ?",
                (name, picture_url, now_iso, by_sub["id"]),
            )
        return connection.execute("SELECT * FROM users WHERE id = ?", (by_sub["id"],)).fetchone()

    by_email = connection.execute(
        "SELECT * FROM users WHERE email = ?",
        (email_norm,),
    ).fetchone()
    if by_email is not None:
        if not bool(by_email["active"]):
            with connection:
                record_audit_event(
                    connection,
                    action="auth.google.failed",
                    user_id=by_email["id"],
                    user_email=by_email["email"],
                    target_type="user",
                    target_id=by_email["id"],
                    details={"reason": "user_deactivated"},
                    ip_address=ip_address,
                )
            raise GoogleOAuthError("Not invited", status_code=403)

        existing_sub = by_email["google_sub"]
        if existing_sub is not None and existing_sub != sub:
            with connection:
                record_audit_event(
                    connection,
                    action="auth.google.failed",
                    user_id=by_email["id"],
                    user_email=by_email["email"],
                    target_type="user",
                    target_id=by_email["id"],
                    details={"reason": "sub_mismatch"},
                    ip_address=ip_address,
                )
            raise GoogleOAuthError("Account identity mismatch.", status_code=403)

        with connection:
            connection.execute(
                """
                UPDATE users
                SET google_sub = ?,
                    name = COALESCE(?, name),
                    picture_url = COALESCE(?, picture_url),
                    updated_at = ?
                WHERE id = ?
                """,
                (sub, name, picture_url, now_iso, by_email["id"]),
            )
        return connection.execute("SELECT * FROM users WHERE id = ?", (by_email["id"],)).fetchone()

    if email_norm not in allowed_emails_from_env():
        logger.warning("Google OAuth callback failed reason=not_invited")
        with connection:
            record_audit_event(
                connection,
                action="auth.google.not_invited",
                user_email=email_norm,
                target_type="session",
                ip_address=ip_address,
                details={"reason": "not_invited"},
            )
        raise GoogleOAuthError(
            "Not invited",
            status_code=403,
            audit_action="auth.google.not_invited",
            error_code="not_invited",
        )

    user_id = str(uuid4())
    display_name = name or email_norm
    with connection:
        connection.execute(
            """
            INSERT INTO users (
                id, email, display_name, role, password_hash,
                google_sub, auth_provider, name, picture_url,
                active, created_at, updated_at
            ) VALUES (?, ?, ?, 'member', '', ?, 'google', ?, ?, 1, ?, ?)
            """,
            (user_id, email_norm, display_name, sub, name, picture_url, now_iso, now_iso),
        )
        record_audit_event(
            connection,
            action="user.auto_created_google",
            user_id=user_id,
            user_email=email_norm,
            target_type="user",
            target_id=user_id,
            ip_address=ip_address,
            details={"role": "member"},
        )
    return connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
