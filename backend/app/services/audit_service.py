from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

from fastapi import Request

from app.schemas.auth import AuditLogEntryResponse
from app.security import redact_secrets


def _sanitize_details(details: dict[str, Any] | None) -> str | None:
    if not details:
        return None
    serialized = json.dumps(details, ensure_ascii=False, default=str)
    return redact_secrets(serialized)


def record_audit_event(
    connection: sqlite3.Connection,
    *,
    action: str,
    user_id: str | None = None,
    user_email: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    workspace_id: str | None = None,
    details: dict[str, Any] | None = None,
    ip_address: str | None = None,
    commit: bool = False,
) -> int:
    now_iso = datetime.now(timezone.utc).isoformat()
    cursor = connection.execute(
        """
        INSERT INTO audit_log (
            user_id, user_email, action, target_type, target_id,
            workspace_id, details_json, ip_address, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            user_email,
            action,
            target_type,
            target_id,
            workspace_id,
            _sanitize_details(details),
            ip_address,
            now_iso,
        ),
    )
    if commit:
        connection.commit()
    return int(cursor.lastrowid)


def record_request_audit(
    connection: sqlite3.Connection,
    request: Request,
    *,
    action: str,
    target_type: str | None = None,
    target_id: str | None = None,
    workspace_id: str | None = None,
    details: dict[str, Any] | None = None,
    commit: bool = False,
) -> int:
    user = getattr(request.state, "current_user", None)
    resolved_workspace_id = workspace_id or getattr(request.state, "active_workspace_id", None)
    ip_address = request.client.host if request.client and request.client.host else "local"
    return record_audit_event(
        connection,
        action=action,
        user_id=getattr(user, "id", None),
        user_email=getattr(user, "email", None),
        target_type=target_type,
        target_id=target_id,
        workspace_id=resolved_workspace_id,
        details=details,
        ip_address=ip_address,
        commit=commit,
    )


def list_audit_log(
    connection: sqlite3.Connection,
    *,
    action: str | None = None,
    workspace_id: str | None = None,
    limit: int = 100,
) -> list[AuditLogEntryResponse]:
    bounded_limit = max(1, min(limit, 500))
    conditions: list[str] = []
    params: list[Any] = []
    if action:
        conditions.append("action = ?")
        params.append(action)
    if workspace_id is not None:
        conditions.append("(workspace_id = ? OR workspace_id IS NULL)")
        params.append(workspace_id)
    where_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    rows = connection.execute(
        f"""
        SELECT id, user_id, user_email, action, target_type, target_id,
               details_json, ip_address, created_at
        FROM audit_log
        {where_sql}
        ORDER BY id DESC
        LIMIT ?
        """,
        (*params, bounded_limit),
    ).fetchall()
    return [
        AuditLogEntryResponse(
            id=row["id"],
            user_id=row["user_id"],
            user_email=row["user_email"],
            action=row["action"],
            target_type=row["target_type"],
            target_id=row["target_id"],
            details_json=row["details_json"],
            ip_address=row["ip_address"],
            created_at=datetime.fromisoformat(row["created_at"]),
        )
        for row in rows
    ]
