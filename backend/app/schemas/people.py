from datetime import datetime
import json
import re
from typing import Literal
from zoneinfo import available_timezones

from pydantic import BaseModel, ConfigDict, Field, field_validator

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class PersonBase(BaseModel):
    display_name: str
    aliases: list[str] = Field(default_factory=list)
    email: str | None = None
    timezone: str | None = None
    trello_member_id: str | None = None
    slack_user_id: str | None = None
    active: bool = True


class PersonCreate(PersonBase):
    model_config = ConfigDict(extra="forbid")

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Display name cannot be empty")
        return s

    @field_validator("aliases")
    @classmethod
    def validate_aliases(cls, v: list[str]) -> list[str]:
        cleaned = []
        seen = set()
        for alias in v:
            a = alias.strip()
            if not a:
                continue
            lower = a.casefold()
            if lower in seen:
                continue
            seen.add(lower)
            cleaned.append(a)
        return cleaned

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        if not s:
            return None
        if not EMAIL_REGEX.match(s):
            raise ValueError("Invalid email format")
        return s

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        if not s:
            return None
        if s not in available_timezones():
            raise ValueError(f"Invalid IANA timezone: {s}")
        return s


class PersonUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str | None = None
    aliases: list[str] | None = None
    email: str | None = None
    timezone: str | None = None
    trello_member_id: str | None = None
    slack_user_id: str | None = None
    active: bool | None = None

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        if not s:
            raise ValueError("Display name cannot be empty")
        return s

    @field_validator("aliases")
    @classmethod
    def validate_aliases(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        cleaned = []
        seen = set()
        for alias in v:
            a = alias.strip()
            if not a:
                continue
            lower = a.casefold()
            if lower in seen:
                continue
            seen.add(lower)
            cleaned.append(a)
        return cleaned

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        if not s:
            return None
        if not EMAIL_REGEX.match(s):
            raise ValueError("Invalid email format")
        return s

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        if not s:
            return None
        if s not in available_timezones():
            raise ValueError(f"Invalid IANA timezone: {s}")
        return s


class PersonResponse(BaseModel):
    id: str
    display_name: str
    aliases: list[str]
    email: str | None = None
    timezone: str | None = None
    trello_member_id: str | None = None
    slack_user_id: str | None = None
    active: bool
    created_at: datetime
    updated_at: datetime


class PersonSuggestion(BaseModel):
    name: str
    source_count: int
    sources: list[str]
