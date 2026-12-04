from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

UserRole = Literal["admin", "member"]
AuthProvider = Literal["google", "password"]


def _validate_email(value: str) -> str:
    cleaned = value.strip().casefold()
    if not cleaned or "@" not in cleaned or cleaned.startswith("@") or cleaned.endswith("@"):
        raise ValueError("Provide a valid email address.")
    local, _, domain = cleaned.partition("@")
    if not local or "." not in domain or domain.startswith(".") or domain.endswith("."):
        raise ValueError("Provide a valid email address.")
    return cleaned


def _validate_password(value: str) -> str:
    if len(value) < 12:
        raise ValueError("Password must be at least 12 characters long.")
    if not value.strip():
        raise ValueError("Password cannot be blank.")
    return value


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.strip().casefold()


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=12, max_length=256)

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, value: str) -> str:
        return _validate_password(value)


class UserCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254)
    display_name: str = Field(min_length=1, max_length=120)
    role: UserRole = "member"
    password: str = Field(min_length=12, max_length=256)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return _validate_email(value)

    @field_validator("display_name")
    @classmethod
    def normalize_display_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Display name cannot be empty.")
        return cleaned

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        return _validate_password(value)


class ResetPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    new_password: str = Field(min_length=12, max_length=256)

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, value: str) -> str:
        return _validate_password(value)


class UserResponse(BaseModel):
    id: str
    email: str
    display_name: str
    role: UserRole
    active: bool
    auth_provider: AuthProvider = "password"
    name: str | None = None
    picture_url: str | None = None
    created_at: datetime
    updated_at: datetime


class AuthSessionResponse(BaseModel):
    user: UserResponse
    csrf_token: str


class AuthConfigResponse(BaseModel):
    google_enabled: bool
    password_login_enabled: bool


class AuditLogEntryResponse(BaseModel):
    id: int
    user_id: str | None = None
    user_email: str | None = None
    action: str
    target_type: str | None = None
    target_id: str | None = None
    details_json: str | None = None
    ip_address: str | None = None
    created_at: datetime
