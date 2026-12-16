from __future__ import annotations

import re
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

# Pragmatic check (no email-validator dependency): one @, a dotted domain, no spaces or controls.
_EMAIL = re.compile(r"^[^@\s]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")

InviteRole = Literal["admin", "operator", "viewer", "user"]
InviteLanguage = Literal["es", "en"]


def normalize_email(value: str) -> str:
    v = (value or "").strip().lower()
    if len(v) > 254 or not _EMAIL.match(v):
        raise ValueError("Email inválido")
    return v


class InvitationCreate(BaseModel):
    email: str
    role: InviteRole = "user"
    group_ids: list[int] = Field(default_factory=list, max_length=100)
    expires_in_days: int = Field(default=7, ge=1, le=30)
    language: InviteLanguage = "es"
    org_id: Optional[int] = None  # superadmins only

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        return normalize_email(v)


class InvitationResend(BaseModel):
    expires_in_days: int = Field(default=7, ge=1, le=30)
    language: Optional[InviteLanguage] = None


class GroupRef(BaseModel):
    id: int
    name: str


class InvitationOut(BaseModel):
    id: int
    org_id: int
    org_name: Optional[str] = None
    email: str
    role: str
    groups: list[GroupRef] = []
    language: str
    status: Literal["pending", "accepted", "expired", "revoked"]
    created_at: datetime
    expires_at: datetime
    accepted_at: Optional[datetime] = None
    revoked_at: Optional[datetime] = None
    created_by_name: Optional[str] = None
    accepted_username: Optional[str] = None
    email_sent_at: Optional[datetime] = None
    email_error: Optional[str] = None


class InvitationIssued(InvitationOut):
    """Right after creating or resending: the only time the token and link are shown."""
    token: str
    invite_url: str
    email_status: Literal["sent", "failed", "not_configured"]


class InvitationPublic(BaseModel):
    """What the invite page may show: never anything beyond the organization, email and role."""
    org_name: str
    email: str
    role: str
    expires_at: datetime
    suggested_username: str
    sso_enabled: bool
    sso_label: Optional[str] = None


class InvitationAccept(BaseModel):
    username: str = Field(..., min_length=3, max_length=50, pattern=r"^[a-zA-Z0-9_-]+$")
    password: str = Field(..., min_length=8, max_length=128)
    password_confirm: str = Field(..., min_length=8, max_length=128)


class InvitationAccepted(BaseModel):
    username: str
    dashboard: bool  # True: the session cookies are set, go to the panel
