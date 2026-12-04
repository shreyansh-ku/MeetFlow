from __future__ import annotations

import hmac
import os
import secrets
from sqlite3 import Connection
from typing import Iterator

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse

from app.schemas.auth import (
    AuthConfigResponse,
    AuthSessionResponse,
    ChangePasswordRequest,
    LoginRequest,
    UserResponse,
)
from app.services.audit_service import record_audit_event, record_request_audit
from app.services.auth_service import (
    InvalidCredentialsError,
    LoginLockedError,
    MemberPasswordLoginBlockedError,
    PasswordLoginDisabledError,
    authenticate_user,
    clear_session_cookies,
    create_session_for_user,
    hash_password,
    require_user,
    revoke_session,
    revoke_user_sessions,
    set_session_cookies,
    verify_password,
)
from app.services.google_oauth_service import (
    GoogleOAuthError,
    OAUTH_STATE_COOKIE_NAME,
    build_google_authorize_url,
    build_pkce_pair,
    clear_oauth_state_cookie,
    exchange_code_for_id_token,
    fetch_google_jwks,
    is_google_oauth_enabled,
    is_password_login_enabled,
    resolve_or_create_google_user,
    set_oauth_state_cookie,
    sign_oauth_state,
    validate_safe_next_path,
    verify_google_id_token,
    verify_oauth_state,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def get_connection(request: Request) -> Iterator[Connection]:
    connection = request.app.state.database.connect()
    try:
        yield connection
    finally:
        connection.close()


@router.get("/config", response_model=AuthConfigResponse)
def auth_config() -> AuthConfigResponse:
    return AuthConfigResponse(
        google_enabled=is_google_oauth_enabled(),
        password_login_enabled=is_password_login_enabled(),
    )


@router.get("/google/login")
def google_login(
    request: Request,
    next: str | None = Query(default=None),
) -> RedirectResponse:
    if not is_google_oauth_enabled():
        raise HTTPException(status_code=503, detail="Google OAuth is not configured.")

    try:
        safe_next = validate_safe_next_path(next)
    except GoogleOAuthError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error

    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    code_verifier, code_challenge = build_pkce_pair()
    signed_state = sign_oauth_state(
        session_secret=request.app.state.session_secret,
        state=state,
        nonce=nonce,
        code_verifier=code_verifier,
        next_path=safe_next,
    )
    authorize_url = build_google_authorize_url(
        client_id=os.getenv("GOOGLE_CLIENT_ID", "").strip(),
        redirect_uri=os.getenv("GOOGLE_REDIRECT_URI", "").strip(),
        state=state,
        nonce=nonce,
        code_challenge=code_challenge,
        allowed_domain=(os.getenv("GOOGLE_ALLOWED_DOMAIN") or "").strip() or None,
    )
    redirect = RedirectResponse(url=authorize_url, status_code=302)
    set_oauth_state_cookie(redirect, signed_state)
    return redirect


@router.get("/google/callback")
def google_callback(
    request: Request,
    response: Response,
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    connection: Connection = Depends(get_connection),
) -> RedirectResponse:
    if not is_google_oauth_enabled():
        raise HTTPException(status_code=503, detail="Google OAuth is not configured.")

    ip_address = request.client.host if request.client and request.client.host else "local"
    session_secret: bytes = request.app.state.session_secret

    try:
        oauth_state = verify_oauth_state(
            request.cookies.get(OAUTH_STATE_COOKIE_NAME),
            session_secret=session_secret,
        )
        expected_state = str(oauth_state.get("state") or "")
        if not state or not hmac.compare_digest(state, expected_state):
            import logging
            logging.getLogger(__name__).warning("Google OAuth callback failed reason=state_mismatch detail=query_param_mismatch")
            raise GoogleOAuthError(
                "Invalid or expired OAuth state.",
                status_code=400,
                audit_action="auth.google.state_mismatch",
                error_code="state_mismatch",
            )
        if error or not code:
            raise GoogleOAuthError(
                "Google authentication failed.",
                status_code=401,
                error_code="oauth_failed",
            )

        safe_next = validate_safe_next_path(oauth_state.get("next"))
        client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
        client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
        redirect_uri = os.getenv("GOOGLE_REDIRECT_URI", "").strip()
        allowed_domain = (os.getenv("GOOGLE_ALLOWED_DOMAIN") or "").strip() or None

        http_client = getattr(request.app.state, "google_oauth_client", None)
        jwks_provider = getattr(request.app.state, "google_jwks_provider", None)

        id_token = exchange_code_for_id_token(
            code=code,
            code_verifier=str(oauth_state["code_verifier"]),
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect_uri,
            http_client=http_client,
        )
        jwks_data = fetch_google_jwks(
            http_client=http_client,
            jwks_provider=jwks_provider,
        )
        claims = verify_google_id_token(
            id_token,
            client_id=client_id,
            expected_nonce=str(oauth_state["nonce"]),
            jwks_data=jwks_data,
            allowed_domain=allowed_domain,
        )
        user_row = resolve_or_create_google_user(
            connection,
            claims=claims,
            ip_address=ip_address,
        )
        _, raw_token, csrf_token = create_session_for_user(
            connection,
            user_row=user_row,
            ip_address=ip_address,
            session_secret=session_secret,
            audit_action="auth.google.success",
        )
    except GoogleOAuthError as oauth_err:
        clear_oauth_state_cookie(response)
        if oauth_err.audit_action != "auth.google.not_invited":
            with connection:
                record_audit_event(
                    connection,
                    action=oauth_err.audit_action,
                    target_type="session",
                    ip_address=ip_address,
                    details={"error": str(oauth_err)},
                )
        accept = request.headers.get("accept", "")
        if "text/html" in accept:
            frontend_origin = (os.getenv("FRONTEND_URL") or os.getenv("MEETFLOW_PUBLIC_URL") or "").strip().rstrip("/")
            err_redirect = RedirectResponse(
                url=f"{frontend_origin}/login?error={oauth_err.error_code}",
                status_code=302,
            )
            clear_oauth_state_cookie(err_redirect)
            return err_redirect
        raise HTTPException(
            status_code=oauth_err.status_code,
            detail=str(oauth_err),
        ) from oauth_err

    frontend_origin = (os.getenv("FRONTEND_URL") or os.getenv("MEETFLOW_PUBLIC_URL") or "").strip().rstrip("/")
    target_url = f"{frontend_origin}{safe_next}" if frontend_origin else safe_next
    redirect = RedirectResponse(url=target_url, status_code=302)
    clear_oauth_state_cookie(redirect)
    set_session_cookies(redirect, raw_token=raw_token, csrf_token=csrf_token)
    return redirect


@router.post("/login", response_model=AuthSessionResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    connection: Connection = Depends(get_connection),
) -> AuthSessionResponse:
    ip_address = request.client.host if request.client and request.client.host else "local"
    session_secret: bytes = request.app.state.session_secret
    try:
        user, raw_token, csrf_token = authenticate_user(
            connection,
            email=payload.email,
            password=payload.password,
            ip_address=ip_address,
            session_secret=session_secret,
        )
    except LoginLockedError as error:
        raise HTTPException(status_code=429, detail=str(error)) from error
    except (PasswordLoginDisabledError, MemberPasswordLoginBlockedError) as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except InvalidCredentialsError as error:
        raise HTTPException(status_code=401, detail=str(error)) from error

    set_session_cookies(response, raw_token=raw_token, csrf_token=csrf_token)
    return AuthSessionResponse(user=user, csrf_token=csrf_token)


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    user: UserResponse = Depends(require_user),
    connection: Connection = Depends(get_connection),
) -> dict[str, bool]:
    session_id = getattr(request.state, "session_id", None)
    with connection:
        if session_id:
            revoke_session(connection, session_id)
        record_request_audit(
            connection,
            request,
            action="auth.logout",
            target_type="session",
            target_id=session_id,
        )
    clear_session_cookies(response)
    return {"ok": True}


@router.get("/me", response_model=AuthSessionResponse)
def me(
    request: Request,
    user: UserResponse = Depends(require_user),
) -> AuthSessionResponse:
    return AuthSessionResponse(
        user=user,
        csrf_token=request.state.csrf_token,
    )


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    user: UserResponse = Depends(require_user),
    connection: Connection = Depends(get_connection),
) -> dict[str, bool]:
    row = connection.execute(
        "SELECT password_hash FROM users WHERE id = ?",
        (user.id,),
    ).fetchone()
    if row is None or not row["password_hash"] or not verify_password(row["password_hash"], payload.current_password):
        raise HTTPException(status_code=401, detail="Current password is incorrect.")

    new_hash = hash_password(payload.new_password)
    session_id = getattr(request.state, "session_id", None)
    with connection:
        from datetime import datetime, timezone

        now_iso = datetime.now(timezone.utc).isoformat()
        connection.execute(
            "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
            (new_hash, now_iso, user.id),
        )
        revoke_user_sessions(connection, user.id, except_session_id=session_id, now_iso=now_iso)
        record_request_audit(
            connection,
            request,
            action="auth.password_changed",
            target_type="user",
            target_id=user.id,
        )
    return {"ok": True}
