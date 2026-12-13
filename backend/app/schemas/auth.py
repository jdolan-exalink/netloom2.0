from datetime import datetime

from pydantic import BaseModel, field_validator


class LoginRequest(BaseModel):
    username: str
    password: str
    auth_method: str = "auto"
    otp: str | None = None  # TOTP or a recovery code, when the account has MFA


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        return v


class UserCreateRequest(BaseModel):
    username: str
    password: str
    is_admin: bool = False

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        return v


class UserResetPasswordRequest(BaseModel):
    new_password: str

    @field_validator("new_password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        return v


class UserResponse(BaseModel):
    id: int
    username: str
    must_change_password: bool
    onboarding_completed: bool
    is_admin: bool
    role: str = "admin"
    totp_enabled: bool = False
    mfa_setup_required: bool = False  # the server requires MFA and this account has none yet
    last_login_at: datetime | None = None
    created_at: datetime | None = None
    org_id: int = 1
    org_name: str | None = None
    is_superadmin: bool = False

    model_config = {"from_attributes": True}


class MessageResponse(BaseModel):
    message: str
