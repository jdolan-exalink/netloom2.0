from datetime import datetime

from pydantic import BaseModel


class AlertResponse(BaseModel):
    id: int
    kind: str
    severity: str
    subject: str | None
    subject_id: int | None
    message: str
    created_at: datetime
    resolved_at: datetime | None
    acknowledged_at: datetime | None
    acknowledged_by: int | None

    model_config = {"from_attributes": True}


class ChecklistItem(BaseModel):
    id: str
    done: bool
    link: str
    optional: bool = False


class ChecklistResponse(BaseModel):
    items: list[ChecklistItem]
    done: int
    total: int
