from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import require_password_changed
from app.models.user import User
from app.schemas.topology import Topology
from app.services.topology_service import build_topology
from app.services.wg_service import get_peer_statuses

router = APIRouter(prefix="/api/topology", tags=["topology"])


@router.get("", response_model=Topology)
def get_topology(db: Session = Depends(get_db), _: User = Depends(require_password_changed)):
    return build_topology(db, get_peer_statuses())
