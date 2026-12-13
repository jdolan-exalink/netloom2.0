"""Home "Primeros pasos": what is already set up, computed from real state."""
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.dependencies import require_admin
from app.models.group import Policy
from app.models.network import Network
from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.models.user import User
from app.schemas.alert import ChecklistItem, ChecklistResponse
from app.services import backup_service
from app.services.alert_service import BACKUP_MAX_AGE

router = APIRouter(prefix="/api/setup", tags=["setup"])

PLACEHOLDER_ENDPOINTS = {"", "vpn.example.com"}


def build_checklist(db: Session) -> list[ChecklistItem]:
    cfg = db.query(ServerConfig).first()
    backup_ts = backup_service.last_backup_at()
    recent_backup = backup_ts is not None and (
        datetime.now(timezone.utc).timestamp() - backup_ts < BACKUP_MAX_AGE.total_seconds()
    )
    people = db.query(User).filter(User.is_admin == False, User.auth_source != "machine").count()  # noqa: E712
    return [
        ChecklistItem(id="server", link="/system/server",
                      done=bool(cfg and (cfg.endpoint or "").strip() not in PLACEHOLDER_ENDPOINTS)),
        ChecklistItem(id="site", link="/networks",
                      done=db.query(Network).filter(Network.is_default == False).count() > 0  # noqa: E712
                      or db.query(Peer).filter(Peer.peer_type == "branch_office").count() > 0),
        ChecklistItem(id="person", link="/users", done=people > 0),
        ChecklistItem(id="device", link="/peers",
                      done=db.query(Peer).filter(Peer.peer_type.notin_(["server", "branch_office"])).count() > 0),
        ChecklistItem(id="policy", link="/policies", done=db.query(Policy).count() > 0),
        ChecklistItem(id="tls", link="/system/server",
                      done=bool(settings.tls_enabled and Path(settings.tls_cert_path).exists())),
        # On PostgreSQL backups are pg_dump (outside NetLoom), so the item is optional there.
        ChecklistItem(id="backup", link="/system/backup", done=recent_backup,
                      optional=not backup_service.supported()),
        ChecklistItem(id="mesh", link="/system/server", done=bool(cfg and cfg.mesh_enabled), optional=True),
    ]


@router.get("/checklist", response_model=ChecklistResponse)
def checklist(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    items = build_checklist(db)
    required = [i for i in items if not i.optional]
    return ChecklistResponse(items=items, done=sum(i.done for i in required), total=len(required))
