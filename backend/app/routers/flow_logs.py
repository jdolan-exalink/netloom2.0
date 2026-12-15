"""Flow logs (docs/FLOW-LOGS.md): list/export for admins of an organization, settings for superadmins."""
import csv
import io
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Query as SAQuery, Session

from app.database import get_db
from app.dependencies import current_org, require_admin, require_superadmin
from app.models.flow_log import FlowLog
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services import flow_log_service
from app.services.audit_service import log as audit_log
from app.services.tenancy import OrgScope

router = APIRouter(prefix="/api/flow-logs", tags=["flow-logs"])
settings_router = APIRouter(prefix="/api/system/flow-logs", tags=["flow-logs"])

EXPORT_LIMIT = 50_000
CSV_COLUMNS = ("started_at", "ended_at", "peer_name", "protocol", "src_ip", "src_port", "dst_ip", "dst_port",
               "bytes_out", "bytes_in", "packets_out", "packets_in")


class FlowLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    org_id: int
    peer_id: int | None
    peer_name: str | None
    user_id: int | None
    protocol: str
    src_ip: str
    src_port: int | None
    dst_ip: str
    dst_port: int | None
    started_at: datetime | None
    ended_at: datetime | None
    bytes_out: int | None
    bytes_in: int | None
    packets_out: int | None
    packets_in: int | None


class FlowLogSettings(BaseModel):
    enabled: bool
    retention_days: int = Field(ge=1, le=90)


class FlowLogSettingsResponse(FlowLogSettings):
    running: bool
    last_error: str | None


def _naive_utc(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def query_flows(db: Session, scope: OrgScope, *, peer_id: int | None = None, dst: str | None = None,
                dst_port: int | None = None, protocol: str | None = None, since: datetime | None = None,
                until: datetime | None = None) -> SAQuery:
    q = db.query(FlowLog)
    if scope.org_id is not None:
        q = q.filter(FlowLog.org_id == scope.org_id)
    if peer_id is not None:
        q = q.filter(FlowLog.peer_id == peer_id)
    if dst:
        q = q.filter(FlowLog.dst_ip.contains(dst.strip(), autoescape=True))
    if dst_port is not None:
        q = q.filter(FlowLog.dst_port == dst_port)
    if protocol:
        q = q.filter(FlowLog.protocol == protocol.strip().lower())
    if since is not None:
        q = q.filter(FlowLog.sort_at >= _naive_utc(since))
    if until is not None:
        q = q.filter(FlowLog.sort_at < _naive_utc(until))
    # sort_at is the start (or the end for flows with no start): newest first, served by an index.
    return q.order_by(FlowLog.sort_at.desc(), FlowLog.id.desc())


def _filters(
    peer_id: int | None = Query(None),
    dst: str | None = Query(None, max_length=64),
    dst_port: int | None = Query(None, ge=0, le=65535),
    protocol: str | None = Query(None, max_length=16),
    since: datetime | None = Query(None),
    until: datetime | None = Query(None),
) -> dict:
    return dict(peer_id=peer_id, dst=dst, dst_port=dst_port, protocol=protocol, since=since, until=until)


@router.get("", response_model=list[FlowLogResponse])
def list_flow_logs(
    filters: dict = Depends(_filters),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    return query_flows(db, org, **filters).offset(offset).limit(limit).all()


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat() + "Z"
    text = str(value)
    if isinstance(value, str) and text.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + text  # a device name must never run as a spreadsheet formula
    return text


@router.get("/export.csv")
def export_flow_logs(
    filters: dict = Depends(_filters),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(CSV_COLUMNS)
    for row in query_flows(db, org, **filters).limit(EXPORT_LIMIT):
        writer.writerow([_cell(getattr(row, c)) for c in CSV_COLUMNS])
    return Response(out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="flujos.csv"'})


def _settings(db: Session) -> FlowLogSettingsResponse:
    cfg = db.query(ServerConfig).first()
    return FlowLogSettingsResponse(
        enabled=bool(cfg and cfg.flow_logs_enabled),
        retention_days=(cfg.flow_logs_retention_days if cfg else 7) or 7,
        running=bool(flow_log_service.STATUS.get("running")),
        last_error=flow_log_service.STATUS.get("last_error"),
    )


@settings_router.get("", response_model=FlowLogSettingsResponse)
def get_flow_log_settings(db: Session = Depends(get_db), _: User = Depends(require_superadmin)):
    return _settings(db)


@settings_router.put("", response_model=FlowLogSettingsResponse)
def update_flow_log_settings(body: FlowLogSettings, request: Request, db: Session = Depends(get_db),
                             admin: User = Depends(require_superadmin)):
    cfg = db.query(ServerConfig).first()
    if cfg is None:
        raise HTTPException(status_code=409, detail="El servidor todavía no está configurado")
    before = {"enabled": cfg.flow_logs_enabled, "retention_days": cfg.flow_logs_retention_days}
    cfg.flow_logs_enabled = body.enabled
    cfg.flow_logs_retention_days = body.retention_days
    db.commit()
    audit_log(db, "flow_logs.settings", user_id=admin.id, target_type="server_config", target_id=cfg.id,
              details={"before": before, "after": body.model_dump()},
              ip_address=request.client.host if request.client else None)
    return _settings(db)
