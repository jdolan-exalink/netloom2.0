from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import current_org, require_admin
from app.services.tenancy import OrgScope
from app.models.alert import Alert
from app.models.user import User
from app.schemas.alert import AlertResponse
from app.services import alert_service

router = APIRouter(prefix="/api/alerts", tags=["alerts"])


@router.get("", response_model=list[AlertResponse])
def list_alerts(
    state: Literal["open", "all"] = Query("open"),
    limit: int = Query(200, ge=1, le=1000),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    query = alert_service.scope_alerts(db.query(Alert), org)
    if state == "open":
        query = query.filter(Alert.resolved_at.is_(None))
        return query.order_by(Alert.created_at.desc(), Alert.id.desc()).all()
    return query.order_by(Alert.created_at.desc(), Alert.id.desc()).limit(limit).all()


@router.post("/{alert_id}/ack", response_model=AlertResponse)
def acknowledge_alert(
    alert_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    alert = alert_service.scope_alerts(db.query(Alert), org).filter(Alert.id == alert_id).first()
    if not alert:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert not found")
    return alert_service.acknowledge(db, alert, user.id)
