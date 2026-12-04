from __future__ import annotations

from sqlite3 import Connection
from typing import Iterator

from fastapi import APIRouter, Depends, Query, Request, Response, status

from app.schemas.auth import UserResponse
from app.schemas.workspace import (
    WorkspaceCreateRequest,
    WorkspaceInviteCreateRequest,
    WorkspaceInviteResponse,
    WorkspaceMemberResponse,
    WorkspaceMemberRoleUpdateRequest,
    WorkspaceMembersResponse,
    WorkspaceResponse,
)
from app.services.audit_service import record_request_audit
from app.services.auth_service import require_user
from app.services.workspace_service import (
    create_workspace,
    create_workspace_invite,
    deactivate_workspace_member,
    get_workspace_members_and_invites,
    list_user_workspaces,
    reactivate_workspace_member,
    remove_workspace_member,
    require_workspace_admin,
    revoke_workspace_invite,
    update_workspace_member_role,
)

router = APIRouter(
    prefix="/workspaces",
    tags=["workspaces"],
    dependencies=[Depends(require_user)],
)


def get_connection(request: Request) -> Iterator[Connection]:
    connection = request.app.state.database.connect()
    try:
        yield connection
    finally:
        connection.close()


@router.get("", response_model=list[WorkspaceResponse])
def get_my_workspaces(
    current_user: UserResponse = Depends(require_user),
    connection: Connection = Depends(get_connection),
) -> list[WorkspaceResponse]:
    return list_user_workspaces(connection, current_user.id)


@router.post("", response_model=WorkspaceResponse, status_code=status.HTTP_201_CREATED)
def create_new_workspace(
    payload: WorkspaceCreateRequest,
    request: Request,
    current_user: UserResponse = Depends(require_user),
    connection: Connection = Depends(get_connection),
) -> WorkspaceResponse:
    with connection:
        workspace = create_workspace(
            connection,
            name=payload.name,
            created_by=current_user.id,
        )
        record_request_audit(
            connection,
            request,
            action="workspace.created",
            target_type="workspace",
            target_id=workspace.id,
            workspace_id=workspace.id,
            details={"name": workspace.name},
        )
    return workspace


@router.get("/{workspace_id}/members", response_model=WorkspaceMembersResponse)
def list_members(
    workspace_id: str,
    include_revoked: bool = Query(default=False),
    current_user: UserResponse = Depends(require_user),
    connection: Connection = Depends(get_connection),
) -> WorkspaceMembersResponse:
    return get_workspace_members_and_invites(
        connection, workspace_id, current_user.id, include_revoked=include_revoked
    )


@router.post(
    "/{workspace_id}/invites",
    response_model=WorkspaceInviteResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_workspace_admin)],
)
def create_invite(
    workspace_id: str,
    payload: WorkspaceInviteCreateRequest,
    request: Request,
    current_user: UserResponse = Depends(require_user),
    connection: Connection = Depends(get_connection),
) -> WorkspaceInviteResponse:
    with connection:
        invite = create_workspace_invite(
            connection,
            workspace_id=workspace_id,
            actor_user_id=current_user.id,
            email=payload.email,
            role=payload.role,
        )
        record_request_audit(
            connection,
            request,
            action="workspace.invite_created",
            target_type="workspace_invite",
            target_id=invite.id,
            workspace_id=workspace_id,
            details={"email": invite.email, "role": invite.role},
        )
    return invite


@router.delete(
    "/{workspace_id}/invites/{invite_id}",
    response_model=WorkspaceInviteResponse,
    dependencies=[Depends(require_workspace_admin)],
)
def delete_invite(
    workspace_id: str,
    invite_id: str,
    request: Request,
    current_user: UserResponse = Depends(require_user),
    connection: Connection = Depends(get_connection),
) -> WorkspaceInviteResponse:
    with connection:
        invite = revoke_workspace_invite(
            connection,
            workspace_id=workspace_id,
            actor_user_id=current_user.id,
            invite_id=invite_id,
        )
        record_request_audit(
            connection,
            request,
            action="workspace.invite_revoked",
            target_type="workspace_invite",
            target_id=invite_id,
            workspace_id=workspace_id,
            details={"email": invite.email},
        )
    return invite


@router.patch(
    "/{workspace_id}/members/{user_id}",
    response_model=WorkspaceMemberResponse,
    dependencies=[Depends(require_workspace_admin)],
)
def patch_member_role(
    workspace_id: str,
    user_id: str,
    payload: WorkspaceMemberRoleUpdateRequest,
    request: Request,
    current_user: UserResponse = Depends(require_user),
    connection: Connection = Depends(get_connection),
) -> WorkspaceMemberResponse:
    with connection:
        member = update_workspace_member_role(
            connection,
            workspace_id=workspace_id,
            actor_user_id=current_user.id,
            target_user_id=user_id,
            new_role=payload.role,
        )
        record_request_audit(
            connection,
            request,
            action="workspace.member_role_updated",
            target_type="workspace_member",
            target_id=user_id,
            workspace_id=workspace_id,
            details={"role": payload.role},
        )
    return member


@router.post(
    "/{workspace_id}/members/{user_id}/deactivate",
    response_model=WorkspaceMemberResponse,
    dependencies=[Depends(require_workspace_admin)],
)
def post_deactivate_member(
    workspace_id: str,
    user_id: str,
    request: Request,
    current_user: UserResponse = Depends(require_user),
    connection: Connection = Depends(get_connection),
) -> WorkspaceMemberResponse:
    with connection:
        member = deactivate_workspace_member(
            connection,
            workspace_id=workspace_id,
            actor_user_id=current_user.id,
            target_user_id=user_id,
        )
        record_request_audit(
            connection,
            request,
            action="workspace.member_deactivated",
            target_type="workspace_member",
            target_id=user_id,
            workspace_id=workspace_id,
            details={"email": member.email},
        )
    return member


@router.post(
    "/{workspace_id}/members/{user_id}/reactivate",
    response_model=WorkspaceMemberResponse,
    dependencies=[Depends(require_workspace_admin)],
)
def post_reactivate_member(
    workspace_id: str,
    user_id: str,
    request: Request,
    current_user: UserResponse = Depends(require_user),
    connection: Connection = Depends(get_connection),
) -> WorkspaceMemberResponse:
    with connection:
        member = reactivate_workspace_member(
            connection,
            workspace_id=workspace_id,
            actor_user_id=current_user.id,
            target_user_id=user_id,
        )
        record_request_audit(
            connection,
            request,
            action="workspace.member_reactivated",
            target_type="workspace_member",
            target_id=user_id,
            workspace_id=workspace_id,
            details={"email": member.email},
        )
    return member


@router.delete(
    "/{workspace_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_workspace_admin)],
)
def delete_member(
    workspace_id: str,
    user_id: str,
    request: Request,
    current_user: UserResponse = Depends(require_user),
    connection: Connection = Depends(get_connection),
) -> Response:
    with connection:
        remove_workspace_member(
            connection,
            workspace_id=workspace_id,
            actor_user_id=current_user.id,
            target_user_id=user_id,
        )
        record_request_audit(
            connection,
            request,
            action="workspace.member_removed",
            target_type="workspace_member",
            target_id=user_id,
            workspace_id=workspace_id,
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
