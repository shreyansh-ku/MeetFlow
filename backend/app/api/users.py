from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from sqlite3 import Connection
from typing import Iterator
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.schemas.auth import ResetPasswordRequest, UserCreateRequest, UserResponse
from app.services.audit_service import record_request_audit
from app.services.auth_service import (
    hash_password,
    list_users,
    require_admin,
    revoke_user_sessions,
    row_to_user,
)

router = APIRouter(
    prefix="/users",
    tags=["users"],
    dependencies=[Depends(require_admin)],
)


def get_connection(request: Request) -> Iterator[Connection]:
    connection = request.app.state.database.connect()
    try:
        yield connection
    finally:
        connection.close()


@router.get("", response_model=list[UserResponse])
def get_users(
    connection: Connection = Depends(get_connection),
) -> list[UserResponse]:
    return list_users(connection)


@router.post("", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def create_user(
    payload: UserCreateRequest,
    request: Request,
    connection: Connection = Depends(get_connection),
) -> UserResponse:
    user_id = str(uuid4())
    now_iso = datetime.now(timezone.utc).isoformat()
    password_hash = hash_password(payload.password)

    try:
        with connection:
            connection.execute(
                """
                INSERT INTO users (
                    id, email, display_name, role, password_hash, active, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    user_id,
                    payload.email,
                    payload.display_name,
                    payload.role,
                    password_hash,
                    now_iso,
                    now_iso,
                ),
            )
            record_request_audit(
                connection,
                request,
                action="user.created",
                target_type="user",
                target_id=user_id,
                details={"email": payload.email, "role": payload.role},
            )
    except sqlite3.IntegrityError as error:
        raise HTTPException(
            status_code=409,
            detail="A user with this email already exists.",
        ) from error

    row = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return row_to_user(row)


@router.post("/{user_id}/deactivate", response_model=UserResponse)
def deactivate_user(
    user_id: str,
    request: Request,
    admin_user: UserResponse = Depends(require_admin),
    connection: Connection = Depends(get_connection),
) -> UserResponse:
    target = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")
    if user_id == admin_user.id:
        raise HTTPException(status_code=409, detail="You cannot deactivate your own account.")

    if target["role"] == "admin" and bool(target["active"]):
        other_admins = connection.execute(
            "SELECT COUNT(*) AS cnt FROM users WHERE role = 'admin' AND active = 1 AND id != ?",
            (user_id,),
        ).fetchone()["cnt"]
        if other_admins == 0:
            raise HTTPException(status_code=409, detail="Cannot deactivate the last active admin.")

    now_iso = datetime.now(timezone.utc).isoformat()
    with connection:
        connection.execute(
            "UPDATE users SET active = 0, updated_at = ? WHERE id = ?",
            (now_iso, user_id),
        )
        revoke_user_sessions(connection, user_id, now_iso=now_iso)
        record_request_audit(
            connection,
            request,
            action="user.deactivated",
            target_type="user",
            target_id=user_id,
            details={"email": target["email"]},
        )

    refreshed = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return row_to_user(refreshed)


@router.post("/{user_id}/reactivate", response_model=UserResponse)
def reactivate_user(
    user_id: str,
    request: Request,
    connection: Connection = Depends(get_connection),
) -> UserResponse:
    target = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")

    conflict_email = connection.execute(
        "SELECT id FROM users WHERE LOWER(email) = LOWER(?) AND id != ?",
        (target["email"], user_id),
    ).fetchone()
    if conflict_email is not None:
        raise HTTPException(
            status_code=409,
            detail="Cannot reactivate user: another user already uses this email.",
        )

    if target["google_sub"]:
        conflict_sub = connection.execute(
            "SELECT id FROM users WHERE google_sub = ? AND id != ?",
            (target["google_sub"], user_id),
        ).fetchone()
        if conflict_sub is not None:
            raise HTTPException(
                status_code=409,
                detail="Cannot reactivate user: another user already uses this Google account.",
            )

    now_iso = datetime.now(timezone.utc).isoformat()
    with connection:
        connection.execute(
            "UPDATE users SET active = 1, updated_at = ? WHERE id = ?",
            (now_iso, user_id),
        )
        record_request_audit(
            connection,
            request,
            action="user.reactivated",
            target_type="user",
            target_id=user_id,
            details={
                "email": target["email"],
                "role": target["role"],
                "auth_provider": target["auth_provider"],
            },
        )

    refreshed = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return row_to_user(refreshed)


@router.post("/{user_id}/reset-password", response_model=UserResponse)
def reset_user_password(
    user_id: str,
    payload: ResetPasswordRequest,
    request: Request,
    connection: Connection = Depends(get_connection),
) -> UserResponse:
    target = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")

    now_iso = datetime.now(timezone.utc).isoformat()
    new_hash = hash_password(payload.new_password)
    with connection:
        connection.execute(
            "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
            (new_hash, now_iso, user_id),
        )
        revoke_user_sessions(connection, user_id, now_iso=now_iso)
        record_request_audit(
            connection,
            request,
            action="user.password_reset",
            target_type="user",
            target_id=user_id,
            details={"email": target["email"]},
        )

    refreshed = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return row_to_user(refreshed)
