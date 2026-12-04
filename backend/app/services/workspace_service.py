from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import Depends, Header, HTTPException, Request, status

from app.schemas.auth import UserResponse
from app.schemas.workspace import (
    WorkspaceInviteResponse,
    WorkspaceMemberResponse,
    WorkspaceMembersResponse,
    WorkspaceResponse,
)
from app.services.auth_service import require_user


@dataclass(frozen=True)
class ActiveWorkspace:
    id: str
    name: str
    role: str
    is_default: bool


def ensure_user_workspace_on_login(
    connection: sqlite3.Connection,
    user_id: str,
    email: str,
    display_name: str | None = None,
) -> str:
    """
    On login, accept any pending workspace invites matching the user's email.
    If the user still belongs to no workspace, create a personal workspace.
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    normalized_email = email.strip().lower()

    pending_invites = connection.execute(
        """
        SELECT id, workspace_id, role
        FROM workspace_invites
        WHERE LOWER(email) = ? AND status = 'pending'
        ORDER BY created_at ASC, id ASC
        """,
        (normalized_email,),
    ).fetchall()

    if pending_invites:
        first_workspace_id = pending_invites[0]["workspace_id"]
        for invite in pending_invites:
            connection.execute(
                """
                INSERT INTO workspace_members (workspace_id, user_id, role, joined_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(workspace_id, user_id) DO NOTHING
                """,
                (invite["workspace_id"], user_id, invite["role"], now_iso),
            )
            connection.execute(
                """
                UPDATE workspace_invites
                SET status = 'accepted', accepted_at = ?
                WHERE id = ?
                """,
                (now_iso, invite["id"]),
            )
        return first_workspace_id

    existing = connection.execute(
        """
        SELECT workspace_id
        FROM workspace_members
        WHERE user_id = ? AND status = 'active'
        ORDER BY joined_at ASC
        LIMIT 1
        """,
        (user_id,),
    ).fetchone()
    if existing is not None:
        return existing["workspace_id"]

    label = (display_name or normalized_email.split("@", 1)[0]).strip() or "Personal"
    workspace_id = str(uuid4())
    connection.execute(
        """
        INSERT INTO workspaces (id, name, created_by, is_default, created_at)
        VALUES (?, ?, ?, 0, ?)
        """,
        (workspace_id, f"{label}'s workspace", user_id, now_iso),
    )
    connection.execute(
        """
        INSERT INTO workspace_members (workspace_id, user_id, role, joined_at)
        VALUES (?, ?, 'owner', ?)
        """,
        (workspace_id, user_id, now_iso),
    )
    return workspace_id


def resolve_user_workspace(
    connection: sqlite3.Connection,
    user: UserResponse,
    requested_workspace_id: str | None = None,
) -> ActiveWorkspace:
    cleaned_id = requested_workspace_id.strip() if requested_workspace_id else None
    if cleaned_id:
        row = connection.execute(
            """
            SELECT w.id, w.name, w.is_default, wm.role
            FROM workspaces w
            JOIN workspace_members wm ON wm.workspace_id = w.id
            WHERE w.id = ? AND wm.user_id = ? AND wm.status = 'active'
            """,
            (cleaned_id, user.id),
        ).fetchone()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workspace not found.",
            )
        return ActiveWorkspace(
            id=row["id"],
            name=row["name"],
            role=row["role"],
            is_default=bool(row["is_default"]),
        )

    row = connection.execute(
        """
        SELECT w.id, w.name, w.is_default, wm.role
        FROM workspaces w
        JOIN workspace_members wm ON wm.workspace_id = w.id
        WHERE wm.user_id = ? AND wm.status = 'active'
        ORDER BY CASE WHEN wm.role = 'owner' THEN 0 ELSE 1 END,
                 w.is_default DESC,
                 w.created_at DESC
        LIMIT 1
        """,
        (user.id,),
    ).fetchone()
    if row is None:
        workspace_id = ensure_user_workspace_on_login(
            connection, user.id, user.email, user.display_name
        )
        connection.commit()
        row = connection.execute(
            """
            SELECT w.id, w.name, w.is_default, wm.role
            FROM workspaces w
            JOIN workspace_members wm ON wm.workspace_id = w.id
            WHERE w.id = ? AND wm.user_id = ? AND wm.status = 'active'
            """,
            (workspace_id, user.id),
        ).fetchone()
    return ActiveWorkspace(
        id=row["id"],
        name=row["name"],
        role=row["role"],
        is_default=bool(row["is_default"]),
    )


def require_workspace(
    request: Request,
    current_user: UserResponse = Depends(require_user),
    x_workspace_id: str | None = Header(default=None, alias="X-Workspace-Id"),
) -> ActiveWorkspace:
    connection = request.app.state.database.connect()
    try:
        workspace = resolve_user_workspace(connection, current_user, x_workspace_id)
    finally:
        connection.close()
    request.state.active_workspace_id = workspace.id
    return workspace


def require_workspace_admin(
    request: Request,
    current_user: UserResponse = Depends(require_user),
    x_workspace_id: str | None = Header(default=None, alias="X-Workspace-Id"),
) -> ActiveWorkspace:
    path_workspace_id = request.path_params.get("workspace_id")
    target_workspace_id = path_workspace_id or x_workspace_id
    connection = request.app.state.database.connect()
    try:
        workspace = resolve_user_workspace(connection, current_user, target_workspace_id)
    finally:
        connection.close()
    if workspace.role not in ("owner", "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Workspace owner or admin access required.",
        )
    request.state.active_workspace_id = workspace.id
    return workspace


def list_user_workspaces(
    connection: sqlite3.Connection,
    user_id: str,
) -> list[WorkspaceResponse]:
    rows = connection.execute(
        """
        SELECT w.id, w.name, w.created_by, w.is_default, w.created_at, wm.role
        FROM workspaces w
        JOIN workspace_members wm ON wm.workspace_id = w.id
        WHERE wm.user_id = ? AND wm.status = 'active'
        ORDER BY w.is_default DESC, w.created_at ASC, w.id ASC
        """,
        (user_id,),
    ).fetchall()
    return [
        WorkspaceResponse(
            id=row["id"],
            name=row["name"],
            role=row["role"],
            created_by=row["created_by"],
            is_default=bool(row["is_default"]),
            created_at=datetime.fromisoformat(row["created_at"]),
        )
        for row in rows
    ]


def create_workspace(
    connection: sqlite3.Connection,
    *,
    name: str,
    created_by: str,
) -> WorkspaceResponse:
    workspace_id = str(uuid4())
    now_iso = datetime.now(timezone.utc).isoformat()
    connection.execute(
        """
        INSERT INTO workspaces (id, name, created_by, is_default, created_at)
        VALUES (?, ?, ?, 0, ?)
        """,
        (workspace_id, name, created_by, now_iso),
    )
    connection.execute(
        """
        INSERT INTO workspace_members (workspace_id, user_id, role, joined_at)
        VALUES (?, ?, 'owner', ?)
        """,
        (workspace_id, created_by, now_iso),
    )
    return WorkspaceResponse(
        id=workspace_id,
        name=name,
        role="owner",
        created_by=created_by,
        is_default=False,
        created_at=datetime.fromisoformat(now_iso),
    )


def require_workspace_member(
    connection: sqlite3.Connection,
    workspace_id: str,
    user_id: str,
    *,
    allowed_roles: tuple[str, ...] | None = None,
) -> sqlite3.Row:
    row = connection.execute(
        """
        SELECT wm.workspace_id, wm.user_id, wm.role, wm.status
        FROM workspace_members wm
        JOIN workspaces w ON w.id = wm.workspace_id
        WHERE wm.workspace_id = ? AND wm.user_id = ? AND wm.status = 'active'
        """,
        (workspace_id, user_id),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    if allowed_roles is not None and row["role"] not in allowed_roles:
        raise HTTPException(
            status_code=403,
            detail="Workspace owner or admin access required.",
        )
    return row


def get_workspace_members_and_invites(
    connection: sqlite3.Connection,
    workspace_id: str,
    actor_user_id: str,
    *,
    include_revoked: bool = False,
) -> WorkspaceMembersResponse:
    require_workspace_member(connection, workspace_id, actor_user_id)
    member_rows = connection.execute(
        """
        SELECT wm.user_id, u.email, u.display_name, u.role AS user_role,
               wm.role, wm.status AS member_status, u.active, wm.joined_at
        FROM workspace_members wm
        JOIN users u ON u.id = wm.user_id
        WHERE wm.workspace_id = ?
        ORDER BY wm.joined_at ASC, u.email ASC
        """,
        (workspace_id,),
    ).fetchall()
    invite_status_sql = (
        "status IN ('pending', 'revoked')" if include_revoked else "status = 'pending'"
    )
    invite_rows = connection.execute(
        f"""
        SELECT id, workspace_id, email, role, invited_by, status, created_at, accepted_at
        FROM workspace_invites
        WHERE workspace_id = ? AND {invite_status_sql}
        ORDER BY created_at DESC, id DESC
        """,
        (workspace_id,),
    ).fetchall()
    return WorkspaceMembersResponse(
        workspace_id=workspace_id,
        members=[
            WorkspaceMemberResponse(
                user_id=row["user_id"],
                email=row["email"],
                display_name=row["display_name"],
                user_role=row["user_role"],
                role=row["role"],
                status=row["member_status"],
                active=bool(row["active"]),
                joined_at=datetime.fromisoformat(row["joined_at"]),
            )
            for row in member_rows
        ],
        invites=[
            WorkspaceInviteResponse(
                id=row["id"],
                workspace_id=row["workspace_id"],
                email=row["email"],
                role=row["role"],
                invited_by=row["invited_by"],
                status=row["status"],
                created_at=datetime.fromisoformat(row["created_at"]),
                accepted_at=datetime.fromisoformat(row["accepted_at"])
                if row["accepted_at"]
                else None,
            )
            for row in invite_rows
        ],
    )


def create_workspace_invite(
    connection: sqlite3.Connection,
    *,
    workspace_id: str,
    actor_user_id: str,
    email: str,
    role: str,
) -> WorkspaceInviteResponse:
    require_workspace_member(
        connection, workspace_id, actor_user_id, allowed_roles=("owner", "admin")
    )
    normalized_email = email.strip().lower()
    existing_member = connection.execute(
        """
        SELECT wm.status
        FROM workspace_members wm
        JOIN users u ON u.id = wm.user_id
        WHERE wm.workspace_id = ? AND LOWER(u.email) = ?
        """,
        (workspace_id, normalized_email),
    ).fetchone()
    if existing_member is not None:
        if existing_member["status"] == "deactivated":
            raise HTTPException(
                status_code=409,
                detail="User membership is deactivated; reactivate them from the members list.",
            )
        raise HTTPException(
            status_code=409,
            detail="User is already a member of this workspace.",
        )

    existing_invite = connection.execute(
        """
        SELECT id FROM workspace_invites
        WHERE workspace_id = ? AND LOWER(email) = ? AND status = 'pending'
        """,
        (workspace_id, normalized_email),
    ).fetchone()
    if existing_invite is not None:
        raise HTTPException(
            status_code=409,
            detail="A pending invite already exists for this email.",
        )

    invite_id = str(uuid4())
    now_iso = datetime.now(timezone.utc).isoformat()
    connection.execute(
        """
        INSERT INTO workspace_invites (
            id, workspace_id, email, role, invited_by, status, created_at, accepted_at
        ) VALUES (?, ?, ?, ?, ?, 'pending', ?, NULL)
        """,
        (invite_id, workspace_id, normalized_email, role, actor_user_id, now_iso),
    )
    return WorkspaceInviteResponse(
        id=invite_id,
        workspace_id=workspace_id,
        email=normalized_email,
        role=role,
        invited_by=actor_user_id,
        status="pending",
        created_at=datetime.fromisoformat(now_iso),
        accepted_at=None,
    )


def revoke_workspace_invite(
    connection: sqlite3.Connection,
    *,
    workspace_id: str,
    actor_user_id: str,
    invite_id: str,
) -> WorkspaceInviteResponse:
    require_workspace_member(
        connection, workspace_id, actor_user_id, allowed_roles=("owner", "admin")
    )
    row = connection.execute(
        """
        SELECT id, workspace_id, email, role, invited_by, status, created_at, accepted_at
        FROM workspace_invites
        WHERE id = ? AND workspace_id = ?
        """,
        (invite_id, workspace_id),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Invite not found.")
    if row["status"] != "pending":
        raise HTTPException(status_code=409, detail="Invite is no longer pending.")

    connection.execute(
        "UPDATE workspace_invites SET status = 'revoked' WHERE id = ?",
        (invite_id,),
    )
    return WorkspaceInviteResponse(
        id=row["id"],
        workspace_id=row["workspace_id"],
        email=row["email"],
        role=row["role"],
        invited_by=row["invited_by"],
        status="revoked",
        created_at=datetime.fromisoformat(row["created_at"]),
        accepted_at=None,
    )


def update_workspace_member_role(
    connection: sqlite3.Connection,
    *,
    workspace_id: str,
    actor_user_id: str,
    target_user_id: str,
    new_role: str,
) -> WorkspaceMemberResponse:
    require_workspace_member(
        connection, workspace_id, actor_user_id, allowed_roles=("owner", "admin")
    )
    target = connection.execute(
        """
        SELECT wm.user_id, wm.role, wm.status AS member_status, wm.joined_at,
               u.email, u.display_name, u.role AS user_role, u.active
        FROM workspace_members wm
        JOIN users u ON u.id = wm.user_id
        WHERE wm.workspace_id = ? AND wm.user_id = ?
        """,
        (workspace_id, target_user_id),
    ).fetchone()
    if target is None:
        raise HTTPException(status_code=404, detail="Workspace member not found.")

    if target["role"] == "owner" and target["member_status"] == "active" and new_role != "owner":
        owner_count = connection.execute(
            "SELECT COUNT(*) AS cnt FROM workspace_members WHERE workspace_id = ? AND role = 'owner' AND status = 'active'",
            (workspace_id,),
        ).fetchone()["cnt"]
        if owner_count <= 1:
            raise HTTPException(
                status_code=409,
                detail="Cannot demote the last workspace owner.",
            )

    connection.execute(
        "UPDATE workspace_members SET role = ? WHERE workspace_id = ? AND user_id = ?",
        (new_role, workspace_id, target_user_id),
    )
    return WorkspaceMemberResponse(
        user_id=target["user_id"],
        email=target["email"],
        display_name=target["display_name"],
        user_role=target["user_role"],
        role=new_role,
        status=target["member_status"],
        active=bool(target["active"]),
        joined_at=datetime.fromisoformat(target["joined_at"]),
    )


def deactivate_workspace_member(
    connection: sqlite3.Connection,
    *,
    workspace_id: str,
    actor_user_id: str,
    target_user_id: str,
) -> WorkspaceMemberResponse:
    require_workspace_member(
        connection, workspace_id, actor_user_id, allowed_roles=("owner", "admin")
    )
    if target_user_id == actor_user_id:
        raise HTTPException(
            status_code=409,
            detail="You cannot deactivate your own workspace membership.",
        )
    target = connection.execute(
        """
        SELECT wm.user_id, wm.role, wm.status AS member_status, wm.joined_at,
               u.email, u.display_name, u.role AS user_role, u.active
        FROM workspace_members wm
        JOIN users u ON u.id = wm.user_id
        WHERE wm.workspace_id = ? AND wm.user_id = ?
        """,
        (workspace_id, target_user_id),
    ).fetchone()
    if target is None:
        raise HTTPException(status_code=404, detail="Workspace member not found.")

    if target["role"] == "owner" and target["member_status"] == "active":
        owner_count = connection.execute(
            "SELECT COUNT(*) AS cnt FROM workspace_members WHERE workspace_id = ? AND role = 'owner' AND status = 'active'",
            (workspace_id,),
        ).fetchone()["cnt"]
        if owner_count <= 1:
            raise HTTPException(
                status_code=409,
                detail="Cannot deactivate the last workspace owner.",
            )

    connection.execute(
        "UPDATE workspace_members SET status = 'deactivated' WHERE workspace_id = ? AND user_id = ?",
        (workspace_id, target_user_id),
    )
    return WorkspaceMemberResponse(
        user_id=target["user_id"],
        email=target["email"],
        display_name=target["display_name"],
        user_role=target["user_role"],
        role=target["role"],
        status="deactivated",
        active=bool(target["active"]),
        joined_at=datetime.fromisoformat(target["joined_at"]),
    )


def reactivate_workspace_member(
    connection: sqlite3.Connection,
    *,
    workspace_id: str,
    actor_user_id: str,
    target_user_id: str,
) -> WorkspaceMemberResponse:
    require_workspace_member(
        connection, workspace_id, actor_user_id, allowed_roles=("owner", "admin")
    )
    target = connection.execute(
        """
        SELECT wm.user_id, wm.role, wm.status AS member_status, wm.joined_at,
               u.email, u.display_name, u.role AS user_role, u.active
        FROM workspace_members wm
        JOIN users u ON u.id = wm.user_id
        WHERE wm.workspace_id = ? AND wm.user_id = ?
        """,
        (workspace_id, target_user_id),
    ).fetchone()
    if target is None:
        raise HTTPException(status_code=404, detail="Workspace member not found.")

    connection.execute(
        "UPDATE workspace_members SET status = 'active' WHERE workspace_id = ? AND user_id = ?",
        (workspace_id, target_user_id),
    )
    return WorkspaceMemberResponse(
        user_id=target["user_id"],
        email=target["email"],
        display_name=target["display_name"],
        user_role=target["user_role"],
        role=target["role"],
        status="active",
        active=bool(target["active"]),
        joined_at=datetime.fromisoformat(target["joined_at"]),
    )


def remove_workspace_member(
    connection: sqlite3.Connection,
    *,
    workspace_id: str,
    actor_user_id: str,
    target_user_id: str,
) -> None:
    require_workspace_member(
        connection, workspace_id, actor_user_id, allowed_roles=("owner", "admin")
    )
    target = connection.execute(
        "SELECT role, status FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
        (workspace_id, target_user_id),
    ).fetchone()
    if target is None:
        raise HTTPException(status_code=404, detail="Workspace member not found.")

    if target["role"] == "owner" and target["status"] == "active":
        owner_count = connection.execute(
            "SELECT COUNT(*) AS cnt FROM workspace_members WHERE workspace_id = ? AND role = 'owner' AND status = 'active'",
            (workspace_id,),
        ).fetchone()["cnt"]
        if owner_count <= 1:
            raise HTTPException(
                status_code=409,
                detail="Cannot remove the last workspace owner.",
            )

    connection.execute(
        "DELETE FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
        (workspace_id, target_user_id),
    )
