from __future__ import annotations

import hmac
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from app.schemas.auth import AuditLogEntryResponse
from app.services.audit_service import list_audit_log, record_request_audit
from app.services.auth_service import require_admin
from app.services.workspace_service import ActiveWorkspace, require_workspace

router = APIRouter(tags=["admin"], dependencies=[Depends(require_admin)])


def _cleanup_file(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


@router.get("/admin/audit-log", response_model=list[AuditLogEntryResponse])
def get_audit_log(
    request: Request,
    action: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=100, ge=1, le=500),
    workspace: ActiveWorkspace = Depends(require_workspace),
) -> list[AuditLogEntryResponse]:
    with closing(request.app.state.database.connect()) as connection:
        return list_audit_log(
            connection,
            action=action,
            workspace_id=workspace.id,
            limit=limit,
        )


@router.get("/admin/backup")
def download_database_backup(
    request: Request,
    x_admin_secret: str | None = Header(default=None, alias="X-Admin-Secret"),
    workspace: ActiveWorkspace = Depends(require_workspace),
) -> FileResponse:
    """Create a consistent SQLite snapshot for operators holding ADMIN_SECRET."""
    expected_secret = os.getenv("ADMIN_SECRET", "").strip()
    if not expected_secret:
        raise HTTPException(
            status_code=503,
            detail="Admin backup is disabled because ADMIN_SECRET is not configured.",
        )
    if not x_admin_secret or not hmac.compare_digest(x_admin_secret, expected_secret):
        raise HTTPException(
            status_code=403,
            detail="Invalid or missing admin credentials.",
        )

    database_path: Path = request.app.state.database.path
    if not database_path.is_file():
        raise HTTPException(status_code=404, detail="Database file not found.")

    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
    tmp_path = Path(tmp.name)
    tmp.close()

    try:
        with sqlite3.connect(database_path) as source:
            with sqlite3.connect(tmp_path) as target:
                source.backup(target)
    except sqlite3.Error as error:
        _cleanup_file(tmp_path)
        raise HTTPException(status_code=500, detail="Could not create database backup.") from error

    with closing(request.app.state.database.connect()) as connection:
        record_request_audit(
            connection,
            request,
            action="admin.backup_downloaded",
            target_type="database",
            commit=True,
        )

    return FileResponse(
        path=tmp_path,
        media_type="application/octet-stream",
        filename="meetflow-backup.db",
        background=BackgroundTask(_cleanup_file, tmp_path),
    )
