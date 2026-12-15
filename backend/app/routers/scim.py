"""SCIM 2.0 endpoint for identity providers (docs/superpowers/specs/2026-12-15-scim-design.md).

Authenticated by an `nls_` bearer token of one organization; no cookies, so no CSRF.
"""
import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.scim import ScimToken
from app.services import scim_service
from app.services.scim_service import ScimError

router = APIRouter(prefix="/api/scim/v2", tags=["scim"])
MEDIA = "application/scim+json"
ERROR_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:Error"


def scim(body: dict, status: int = 200) -> JSONResponse:
    return JSONResponse(body, status_code=status, media_type=MEDIA)


def error(status: int, detail: str, scim_type: str | None = None) -> JSONResponse:
    body = {"schemas": [ERROR_SCHEMA], "status": str(status), "detail": detail}
    if scim_type:
        body["scimType"] = scim_type
    return scim(body, status)


class _Unauthorized(Exception):
    pass


def token(request: Request, db: Session = Depends(get_db)) -> ScimToken:
    t = scim_service.authenticate(db, request.headers.get("authorization"))
    if t is None:
        raise _Unauthorized()
    return t


async def _body(request: Request) -> dict:
    try:
        data = json.loads(await request.body() or b"{}")
    except ValueError:
        raise ScimError(400, "Body is not JSON", "invalidSyntax")
    if not isinstance(data, dict):
        raise ScimError(400, "Body must be a JSON object", "invalidSyntax")
    return data


def install_handlers(app) -> None:
    @app.exception_handler(_Unauthorized)
    async def _unauth(request, exc):  # noqa: ANN001
        return error(401, "Missing or invalid SCIM token")

    @app.exception_handler(ScimError)
    async def _scim_error(request, exc: ScimError):  # noqa: ANN001
        return error(exc.status, exc.detail, exc.scim_type)


@router.get("/Users")
def list_users(startIndex: int = 1, count: int | None = None, filter: str | None = None,  # noqa: A002, N803
               t: ScimToken = Depends(token), db: Session = Depends(get_db)):
    return scim(scim_service.list_users(db, t.org_id, filter, startIndex, count))


@router.get("/Users/{scim_id}")
def get_user(scim_id: str, t: ScimToken = Depends(token), db: Session = Depends(get_db)):
    return scim(scim_service.user_resource(scim_service.get_user(db, t.org_id, scim_id)))


@router.post("/Users")
async def create_user(request: Request, t: ScimToken = Depends(token), db: Session = Depends(get_db)):
    u = scim_service.create_user(db, t.org_id, await _body(request))
    return scim(scim_service.user_resource(u), 201)


@router.put("/Users/{scim_id}")
async def replace_user(scim_id: str, request: Request, t: ScimToken = Depends(token), db: Session = Depends(get_db)):
    return scim(scim_service.user_resource(scim_service.replace_user(db, t.org_id, scim_id, await _body(request))))


@router.patch("/Users/{scim_id}")
async def patch_user(scim_id: str, request: Request, t: ScimToken = Depends(token), db: Session = Depends(get_db)):
    return scim(scim_service.user_resource(scim_service.patch_user(db, t.org_id, scim_id, await _body(request))))


@router.delete("/Users/{scim_id}")
def delete_user(scim_id: str, t: ScimToken = Depends(token), db: Session = Depends(get_db)):
    scim_service.delete_user(db, t.org_id, scim_id)
    return Response(status_code=204)


@router.get("/Groups")
def list_groups(startIndex: int = 1, count: int | None = None, filter: str | None = None,  # noqa: A002, N803
                t: ScimToken = Depends(token), db: Session = Depends(get_db)):
    return scim(scim_service.list_groups(db, t.org_id, filter, startIndex, count))


@router.get("/Groups/{gid}")
def get_group(gid: str, t: ScimToken = Depends(token), db: Session = Depends(get_db)):
    return scim(scim_service.group_resource(db, scim_service.get_group(db, t.org_id, gid)))


@router.post("/Groups")
async def create_group(request: Request, t: ScimToken = Depends(token), db: Session = Depends(get_db)):
    g = scim_service.create_group(db, t.org_id, await _body(request))
    return scim(scim_service.group_resource(db, g), 201)


@router.put("/Groups/{gid}")
async def replace_group(gid: str, request: Request, t: ScimToken = Depends(token), db: Session = Depends(get_db)):
    g = scim_service.replace_group(db, t.org_id, gid, await _body(request))
    return scim(scim_service.group_resource(db, g))


@router.patch("/Groups/{gid}")
async def patch_group(gid: str, request: Request, t: ScimToken = Depends(token), db: Session = Depends(get_db)):
    g = scim_service.patch_group(db, t.org_id, gid, await _body(request))
    return scim(scim_service.group_resource(db, g))


@router.delete("/Groups/{gid}")
def delete_group(gid: str, t: ScimToken = Depends(token), db: Session = Depends(get_db)):
    scim_service.delete_group(db, t.org_id, gid)
    return Response(status_code=204)


@router.get("/ServiceProviderConfig")
def service_provider_config(t: ScimToken = Depends(token)):
    return scim(scim_service.service_provider_config())


@router.get("/ResourceTypes")
def resource_types(t: ScimToken = Depends(token)):
    return scim(scim_service.resource_types())


@router.get("/Schemas")
def schemas(t: ScimToken = Depends(token)):
    return scim(scim_service.schemas())
