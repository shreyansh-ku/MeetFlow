from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

WorkspaceRole = Literal["owner", "admin", "member"]
WorkspaceMemberStatus = Literal["active", "deactivated"]
InviteStatus = Literal["pending", "accepted", "revoked"]


class WorkspaceResponse(BaseModel):
    id: str
    name: str
    role: WorkspaceRole
    created_by: str | None = None
    is_default: bool = False
    created_at: datetime


class WorkspaceCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Workspace name cannot be blank.")
        return cleaned


class WorkspaceMemberResponse(BaseModel):
    user_id: str
    email: str
    display_name: str
    user_role: Literal["admin", "member"]
    role: WorkspaceRole
    status: WorkspaceMemberStatus = "active"
    active: bool
    joined_at: datetime


class WorkspaceInviteResponse(BaseModel):
    id: str
    workspace_id: str
    email: str
    role: WorkspaceRole
    invited_by: str | None = None
    status: InviteStatus
    created_at: datetime
    accepted_at: datetime | None = None


class WorkspaceMembersResponse(BaseModel):
    workspace_id: str
    members: list[WorkspaceMemberResponse]
    invites: list[WorkspaceInviteResponse]


class WorkspaceInviteCreateRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)
    role: WorkspaceRole = "member"

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if "@" not in cleaned or "." not in cleaned.split("@", 1)[-1]:
            raise ValueError("Enter a valid email address.")
        return cleaned


class WorkspaceMemberRoleUpdateRequest(BaseModel):
    role: WorkspaceRole
