from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field

SLUG = r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$"


class OrganizationCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    slug: Optional[str] = Field(default=None, pattern=SLUG)
    description: Optional[str] = Field(default=None, max_length=500)


class OrganizationUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    slug: Optional[str] = Field(default=None, pattern=SLUG)
    description: Optional[str] = Field(default=None, max_length=500)


class OrganizationResponse(BaseModel):
    id: int
    name: str
    slug: str
    description: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    user_count: int = 0
    peer_count: int = 0

    model_config = {"from_attributes": True}
