"""App downloads (docs/DESCARGAS.md).

* Public, no session (GET only, so no CSRF): ``/api/downloads`` lists the installers and
  ``/api/downloads/{platform}`` serves one. The apps are public on GitHub already.
* Administration under ``/api/system/downloads``: global (the files are the server's, not an
  organization's), so only superadmins reach it (services/rbac.py). Every change is audited.
"""
import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session
from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import MultipartParser, parse_options_header

from app.config import settings
from app.database import SessionLocal, get_db
from app.dependencies import require_admin
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services import downloads_service as svc
from app.services.audit_service import log as audit_log

public_router = APIRouter(prefix="/api/downloads", tags=["downloads"])
router = APIRouter(prefix="/api/system/downloads", tags=["downloads"])

# Room for the multipart envelope around the file itself.
_MULTIPART_SLACK = 64 * 1024


def _raise(e: svc.DownloadError):
    raise HTTPException(status_code=e.status, detail=e.code) from None


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def page_url(request: Request, db: Session) -> str:
    """The public page, on the panel's public URL when set (like invitation links)."""
    cfg = db.query(ServerConfig).first()
    base = (cfg.public_url if cfg and cfg.public_url else str(request.base_url)).rstrip("/")
    return f"{base}/descargas"


def _listing(request: Request, db: Session) -> dict:
    return {"page_url": page_url(request, db), "items": svc.list_items()}


# ── Public ───────────────────────────────────────────────────────────────────

@public_router.get("")
def list_downloads(request: Request, db: Session = Depends(get_db)):
    return _listing(request, db)


@public_router.api_route("/{platform}", methods=["GET", "HEAD"])
def get_download(platform: str):
    try:
        path, media_type, name = svc.served_file(platform)
    except svc.DownloadError as e:
        _raise(e)
    return FileResponse(path, media_type=media_type, filename=name,
                        headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"})


# ── Administration ───────────────────────────────────────────────────────────

class FetchRequest(BaseModel):
    include_prereleases: bool = True


@router.get("")
def admin_list(request: Request, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return _listing(request, db) | {
        "fetch": svc.fetch_status(),
        "repo": settings.client_releases_repo,
        "has_token": bool(settings.github_token),
        "max_bytes": settings.downloads_max_bytes,
        "min_free_bytes": settings.downloads_min_free_bytes,
        "free_bytes": svc.disk_free(),
    }


@router.get("/fetch")
def fetch_status(_: User = Depends(require_admin)):
    return svc.fetch_status()


def _record_fetch(user_id: int, ip: str | None):
    """Audit the fetch's outcome from its thread, with its own session."""
    def done(status: dict) -> None:
        result = status.get("result") or {}
        with SessionLocal() as db:
            audit_log(db, "downloads.fetched", user_id=user_id, ip_address=ip, details={
                "error": status.get("error"), "release": result.get("release"),
                "platforms": [{k: p.get(k) for k in ("platform", "status", "error", "asset")}
                              for p in result.get("platforms") or []],
            })
    return done


@router.post("/fetch", status_code=202)
def start_fetch(body: FetchRequest, request: Request, db: Session = Depends(get_db),
                admin: User = Depends(require_admin)):
    try:
        status = svc.start_fetch(body.include_prereleases, on_done=_record_fetch(admin.id, _ip(request)))
    except svc.DownloadError as e:
        _raise(e)
    audit_log(db, "downloads.fetch", user_id=admin.id, ip_address=_ip(request),
              details={"repo": settings.client_releases_repo, "include_prereleases": body.include_prereleases})
    return status


@router.post("/{platform}", status_code=201)
async def upload(platform: str, request: Request, db: Session = Depends(get_db),
                 admin: User = Depends(require_admin)):
    """Multipart: ``file`` (required), ``version`` (optional).

    The body is read only after the admin check, only with a Content-Length that fits the cap and
    the disk (411 without one), and is parsed as it arrives straight into a temporary file in the
    downloads dir: never spooled to /tmp, the cap is enforced on every chunk."""
    try:
        svc.check_platform(platform)
        raw = request.headers.get("content-length")
        if raw is None:
            raise svc.DownloadError("length_required")
        length = int(raw)
        if length > settings.downloads_max_bytes + _MULTIPART_SLACK:
            raise svc.DownloadError("too_large")
        # The whole body is an upper bound of the file: nothing else of it is stored.
        await asyncio.to_thread(svc.check_space, min(length, settings.downloads_max_bytes))
    except ValueError:
        raise HTTPException(400, "bad_request") from None
    except svc.DownloadError as e:
        _raise(e)
    ctype, params = parse_options_header(request.headers.get("content-type", ""))
    boundary = params.get(b"boundary")
    if ctype != b"multipart/form-data" or not boundary:
        raise HTTPException(422, "multipart_required")

    receiver = svc.UploadReceiver(platform)
    parser = MultipartParser(boundary, receiver.callbacks(), max_size=length)
    try:
        async for chunk in request.stream():
            if chunk:
                await asyncio.to_thread(parser.write, chunk)
        parser.finalize()
        out = await asyncio.to_thread(receiver.finish)
    except svc.DownloadError as e:
        receiver.abort()
        _raise(e)
    except MultipartParseError:
        receiver.abort()
        raise HTTPException(400, "bad_upload") from None
    except BaseException:
        receiver.abort()
        raise
    audit_log(db, "downloads.upload", user_id=admin.id, ip_address=_ip(request), details={
        "platform": platform, "version": out.get("version"), "size": out.get("size"), "sha256": out.get("sha256"),
        "original_name": out.get("original_name"),
    })
    return out


@router.delete("/{platform}", status_code=204)
def delete(platform: str, request: Request, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    try:
        existed = svc.delete(platform)
    except svc.DownloadError as e:
        _raise(e)
    if not existed:
        raise HTTPException(404, "not_found")
    audit_log(db, "downloads.delete", user_id=admin.id, ip_address=_ip(request), details={"platform": platform})
