from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class EnrollmentKeyCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    reusable: bool = False
    max_uses: int | None = Field(None, ge=1, le=10_000)
    expires_in_hours: int | None = Field(24, ge=1, le=24 * 365)  # None = never expires
    group_ids: list[int] = []
    tunnel_mode: Literal["split", "full"] = "split"
    device_type: Literal["server", "laptop", "router"] = "server"
    overlay_id: int | None = Field(None, ge=1)  # VPN network to join (None: default network, wg0)
    preapproved: bool = True  # machines joining with it skip device approval

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v or "\n" in v:
            raise ValueError("Nombre inválido")
        return v

    @model_validator(mode="after")
    def _single_use_has_no_limit(self):
        if not self.reusable:
            self.max_uses = 1
        return self


class EnrollmentKeyResponse(BaseModel):
    id: int
    org_id: int = 1
    name: str
    key_prefix: str
    reusable: bool
    max_uses: int | None
    uses: int
    group_ids: list[int]
    tunnel_mode: str
    device_type: str
    overlay_id: int | None = None
    overlay_name: str | None = None
    preapproved: bool = True
    expires_at: datetime | None
    revoked_at: datetime | None
    last_used_at: datetime | None
    created_at: datetime
    status: Literal["active", "expired", "exhausted", "revoked"]


class EnrollmentKeyCreated(EnrollmentKeyResponse):
    key: str  # shown once


class EnrollmentQrCreate(BaseModel):
    """A single-use key for the mobile app's QR scan: always one use, always expiring."""
    name: str = Field("Alta por QR", min_length=1, max_length=80)
    expires_in_hours: int = Field(24, ge=1, le=24 * 30)
    group_ids: list[int] = []
    device_type: Literal["server", "laptop", "router"] = "laptop"
    overlay_id: int | None = Field(None, ge=1)

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        return EnrollmentKeyCreate._strip(v)


class EnrollmentQrCreated(EnrollmentKeyCreated):
    uri: str  # netloom://enroll?v=1&server=…&fp=…&key=…&net=… (docs/CLIENT_API.md, "QR enrollment")
    server: str  # host:port of the client API (HTTPS)
    fingerprint: str  # SHA-256 of the client API certificate (DER), 64 lowercase hex
    net: str  # VPN network name, "" for the default network


class ClientEnrollRequest(BaseModel):
    key: str = Field(..., min_length=10, max_length=200)
    hostname: str = Field(..., min_length=1, max_length=63)
    os: str | None = Field(None, max_length=20)
    public_key: str | None = Field(None, max_length=64)  # device-generated key pair (recommended)
