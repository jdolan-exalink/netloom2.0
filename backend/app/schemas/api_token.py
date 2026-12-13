from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class ApiTokenCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    expires_in_days: int | None = Field(None, ge=1, le=3650)  # None = never expires

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v or "\n" in v:
            raise ValueError("Nombre inválido")
        return v


class ApiTokenResponse(BaseModel):
    id: int
    name: str
    prefix: str
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime | None
    revoked_at: datetime | None
    status: Literal["active", "expired", "revoked"]


class ApiTokenCreated(ApiTokenResponse):
    token: str  # shown once
