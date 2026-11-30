import ipaddress

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import require_password_changed
from app.models.user import User
from app.schemas.access import AccessChanges, AccessCheckRequest, AccessCheckResult, AccessMatrix
from app.services import access_service

router = APIRouter(prefix="/api/access", tags=["access"])


@router.get("/matrix", response_model=AccessMatrix)
def get_matrix(db: Session = Depends(get_db), _: User = Depends(require_password_changed)):
    return access_service.get_matrix(db)


@router.post("/changes", response_model=AccessMatrix)
def apply_changes(body: AccessChanges, db: Session = Depends(get_db), user: User = Depends(require_password_changed)):
    try:
        return access_service.apply_changes(db, body.changes, user_id=user.id)
    except access_service.AccessError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e


@router.post("/check", response_model=AccessCheckResult)
def check_access(body: AccessCheckRequest, db: Session = Depends(get_db), _: User = Depends(require_password_changed)):
    try:
        ipaddress.ip_address(body.ip)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid IP address") from e
    try:
        return access_service.check(db, body.peer_id, body.ip)
    except access_service.AccessError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e)) from e
