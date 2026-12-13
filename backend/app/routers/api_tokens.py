"""Personal API tokens for scripts and netloomctl (``Authorization: Bearer nlt_...``)."""
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import require_admin
from app.models.api_token import ApiToken
from app.models.user import User
from app.schemas.api_token import ApiTokenCreate, ApiTokenCreated, ApiTokenResponse
from app.services import api_token_service
from app.services.audit_service import log as audit_log

router = APIRouter(prefix="/api/tokens", tags=["api-tokens"])


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.get("", response_model=list[ApiTokenResponse])
def list_tokens(db: Session = Depends(get_db), user: User = Depends(require_admin)):
    tokens = (
        db.query(ApiToken)
        .filter(ApiToken.user_id == user.id)
        .order_by(ApiToken.created_at.desc(), ApiToken.id.desc())
        .all()
    )
    return [api_token_service.to_dict(t) for t in tokens]


@router.post("", response_model=ApiTokenCreated, status_code=status.HTTP_201_CREATED)
def create_token(
    body: ApiTokenCreate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    token, raw = api_token_service.create_token(db, admin.id, body.name, body.expires_in_days)
    audit_log(db, "api_token.create", user_id=admin.id, target_type="api_token", target_id=token.id,
              details={"name": token.name, "prefix": token.prefix,
                       "expires_at": token.expires_at.isoformat() if token.expires_at else None},
              ip_address=_ip(request))
    return {**api_token_service.to_dict(token), "token": raw}


@router.delete("/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_token(
    token_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    """Revoke a token: normally your own; an administrator may also revoke anyone else's."""
    token = db.query(ApiToken).filter(ApiToken.id == token_id).first()
    if not token:
        raise HTTPException(status_code=404, detail="Token no encontrado")
    # Someone else's token: only a full administrator (role "admin", once roles exist),
    # of the token's organization unless they are a superadmin.
    if token.user_id != user.id and (getattr(user, "role", "admin") != "admin"
                                     or (not user.is_superadmin and token.org_id != user.org_id)):
        raise HTTPException(status_code=404, detail="Token no encontrado")
    api_token_service.revoke_token(db, token)
    audit_log(db, "api_token.revoke", user_id=user.id, target_type="api_token", target_id=token.id,
              details={"name": token.name, "prefix": token.prefix, "owner_id": token.user_id},
              ip_address=_ip(request))


def cli_script_path() -> Path | None:
    """netloomctl ships next to the backend: /app/cli in the image, ../cli in the repo."""
    here = Path(__file__).resolve()
    for base in (here.parents[2], here.parents[3]):
        p = base / "cli" / "netloomctl.py"
        if p.is_file():
            return p
    return None


@router.get("/cli", response_class=Response)
def download_cli(_: User = Depends(require_admin)):
    """The netloomctl command-line client (single Python file, standard library only)."""
    path = cli_script_path()
    if path is None:
        raise HTTPException(status_code=404, detail="CLI not bundled with this server")
    return Response(
        content=path.read_bytes(),
        media_type="text/x-python",
        headers={"Content-Disposition": 'attachment; filename="netloomctl.py"'},
    )
