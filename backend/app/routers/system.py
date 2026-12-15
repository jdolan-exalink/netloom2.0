import shutil
from datetime import datetime
from pydantic import BaseModel, Field
from app.services.audit_service import log as audit_log
from pathlib import Path

import psutil
from fastapi import APIRouter, Depends, HTTPException, UploadFile, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.dependencies import require_admin
from app.models.server_config import ServerConfig
from app.models.user import User
from app.models.group import PeerGroup, ADGroupMapping
from app.schemas.system import (
    ADConfigResponse,
    ADConfigUpdate,
    ADGroupMappingResponse,
    ADGroupMappingCreate,
    ADGroupMappingUpdate,
    ADGroupMappingBulkCreate,
    ADGroupsFromADResponse,
    BackupResponse,
    FirewallStatusResponse,
    FirewallStatusUpdate,
    HealthResponse,
    RegenerateKeyResponse,
    ServerConfigResponse,
    ServerConfigUpdate,
    SystemMetricsResponse,
    TLSConfigResponse,
    TLSConfigUpdate,
    TLSRegenerateCertResponse,
)
from app.services import wg_service
from app.services import ad_service, ad_mapping_service, audit_service, backup_service
from app.utils.wg_keygen import safe_generate_keypair

router = APIRouter(prefix="/api/system", tags=["system"])


@router.get("/health", response_model=HealthResponse)
def health(db: Session = Depends(get_db)):
    try:
        db.execute(__import__("sqlalchemy").text("SELECT 1"))
        db_status = "ok"
    except Exception:
        db_status = "error"

    wg_status = "up" if wg_service.is_interface_up() else "down"

    # Count active tunnels (enabled peers)
    from app.models.peer import Peer
    tunnel_count = db.query(Peer).filter(Peer.is_enabled == True).count()

    # Get server uptime
    import os
    uptime_seconds = 0
    try:
        with open("/proc/uptime", "r") as f:
            uptime_seconds = int(float(f.read().split()[0]))
    except Exception:
        pass

    # Check if server is initialized
    from app.models.server_config import ServerConfig
    server_config = db.query(ServerConfig).first()
    is_initialized = server_config is not None

    return HealthResponse(
        status="ok" if db_status == "ok" else "degraded",
        db=db_status,
        wg_interface=wg_status,
        tunnel_count=tunnel_count,
        uptime_seconds=uptime_seconds,
        is_initialized=is_initialized,
        leader=_leader_status(),
    )


def _leader_status() -> bool:
    from app.main import leader

    return leader.current


@router.get("/server-config", response_model=ServerConfigResponse)
def get_server_config(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    cfg = db.query(ServerConfig).first()
    if not cfg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not initialised")
    return cfg


@router.put("/server-config", response_model=ServerConfigResponse)
def update_server_config(
    body: ServerConfigUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    cfg = db.query(ServerConfig).first()
    if not cfg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not initialised")

    update_data = body.model_dump(exclude_none=True)
    legacy_before = cfg.api_http_enabled
    ports_before = (cfg.api_http_port, cfg.api_https_port)
    before = audit_service.snapshot(cfg, update_data.keys())
    for key, value in update_data.items():
        setattr(cfg, key, value)

    db.commit()
    db.refresh(cfg)

    changes = audit_service.diff(before, audit_service.snapshot(cfg, update_data.keys()))
    if changes:
        audit_service.log(db, "server_config.update", user_id=user.id, target_type="server_config",
                          target_id=cfg.id, changes=changes)

    if cfg.api_http_enabled != legacy_before:
        from app.config import settings as app_settings
        from app.legacy_http import listener

        listener.set_enabled(cfg.api_http_enabled or app_settings.client_api_http_enabled)
        audit_service.log(
            db,
            "security.legacy_http_api_enabled" if cfg.api_http_enabled else "security.legacy_http_api_disabled",
            user_id=user.id,
            target_type="server_config",
            target_id=cfg.id,
            details={"port": app_settings.client_api_port, "insecure": True},
        )

    if (cfg.api_http_port, cfg.api_https_port) != ports_before:
        from app.legacy_http import https_listener, listener as http_listener

        http_listener.set_port(cfg.api_http_port)
        https_listener.set_port(cfg.api_https_port)

    wg_service.apply_config(db)

    return cfg


@router.post("/server-config/regenerate-key", response_model=RegenerateKeyResponse)
def regenerate_keypair(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Regenerate server keypair. This will disconnect all clients."""
    cfg = db.query(ServerConfig).first()
    if not cfg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not initialised")

    private_key, public_key = safe_generate_keypair()
    cfg.private_key = private_key
    cfg.public_key = public_key
    db.commit()
    db.refresh(cfg)

    wg_service.apply_config(db)

    return RegenerateKeyResponse(
        public_key=public_key,
        message="Server keypair regenerated. All clients must update their config files.",
    )


@router.post("/apply-config")
def apply_config(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Apply config to WireGuard. Auto-restarts WG if needed."""
    try:
        wg_service.apply_config(db)
        # Ensure WG is running after applying config
        if not wg_service.is_interface_up():
            try:
                wg_service.bring_up()
            except Exception:
                pass  # May fail on systems without WG kernel module
        return {"message": "Config applied successfully"}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


def _require_backup_support() -> None:
    if not backup_service.supported():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=backup_service.UNSUPPORTED_MESSAGE)


@router.get("/backup/info")
def backup_info(_: User = Depends(require_admin)):
    """Whether the panel can export/restore backups (SQLite) or they are done with pg_dump (PostgreSQL)."""
    supported = backup_service.supported()
    return {
        "supported": supported,
        "engine": "sqlite" if settings.is_sqlite else "postgresql",
        "message": None if supported else backup_service.UNSUPPORTED_MESSAGE,
        "auto": backup_service.auto_info(),
        "backups": backup_service.list_backups() if supported else [],
    }


@router.post("/backup", response_model=BackupResponse)
def backup(
    _: User = Depends(require_admin),
):
    _require_backup_support()
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = Path(settings.db_path).parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    try:
        dest = backup_service.snapshot(backup_dir / f"netloom_{ts}.db")
    except FileNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Database file not found")
    return BackupResponse(message="Backup created", path=str(dest))


@router.post("/wg/up")
def wg_up(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Bring WireGuard interface up. Creates it if needed."""
    if wg_service.is_interface_up():
        return {"message": "WireGuard interface is already up"}
    try:
        wg_service.ensure_interface_up(db)
        return {"message": "WireGuard interface brought up"}
    except RuntimeError as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"WireGuard not available: {str(e)}",
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to bring up WireGuard: {str(e)}",
        )


@router.post("/wg/down")
def wg_down(
    _: User = Depends(require_admin),
):
    """Bring WireGuard interface down."""
    if not wg_service.is_interface_up():
        return {"message": "WireGuard interface is already down"}
    try:
        wg_service.bring_down()
        return {"message": "WireGuard interface brought down"}
    except RuntimeError as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"WireGuard not available: {str(e)}",
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to bring down WireGuard: {str(e)}",
        )


@router.post("/wg/restart")
def wg_restart(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Restart WireGuard: apply config, bring down, bring up."""
    try:
        wg_service.apply_config(db)
        try:
            wg_service.bring_down()
        except Exception:
            pass  # May already be down
        wg_service.bring_up()
        return {"message": "WireGuard restarted successfully"}
    except RuntimeError as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"WireGuard not available: {str(e)}",
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to restart WireGuard: {str(e)}",
        )


@router.get("/firewall", response_model=FirewallStatusResponse)
def get_firewall_status(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Get the firewall enabled/disabled state. When disabled, all traffic is allowed."""
    cfg = db.query(ServerConfig).first()
    if not cfg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not initialised")
    return FirewallStatusResponse(firewall_enabled=cfg.firewall_enabled)


@router.patch("/firewall", response_model=FirewallStatusResponse)
def set_firewall_status(
    body: FirewallStatusUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Enable or disable the firewall. When disabled, all peers can reach all networks."""
    cfg = db.query(ServerConfig).first()
    if not cfg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not initialised")
    cfg.firewall_enabled = body.firewall_enabled
    db.commit()
    db.refresh(cfg)
    from app.services.sync_service import apply_permission_changes
    apply_permission_changes(db)
    return FirewallStatusResponse(firewall_enabled=cfg.firewall_enabled)


@router.get("/metrics", response_model=SystemMetricsResponse)
def get_metrics(_: User = Depends(require_admin)):
    """Return current host CPU, RAM and disk usage."""
    ram = psutil.virtual_memory()
    cpu_percent = psutil.cpu_percent(interval=0.2)
    disk = psutil.disk_usage("/")
    return SystemMetricsResponse(
        ram_percent=round(ram.percent, 1),
        ram_used_gb=round(ram.used / (1024 ** 3), 1),
        ram_total_gb=round(ram.total / (1024 ** 3), 1),
        cpu_percent=round(cpu_percent, 1),
        cpu_count=psutil.cpu_count(logical=True) or 1,
        disk_percent=round(disk.percent, 1),
        disk_used_gb=round(disk.used / (1024 ** 3), 1),
        disk_total_gb=round(disk.total / (1024 ** 3), 1),
    )


@router.get("/backup/export")
def export_backup(_: User = Depends(require_admin)):
    """Download a consistent database snapshot (and .env, if present) as a zip."""
    _require_backup_support()
    try:
        content = backup_service.build_export()
    except FileNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Database file not found")
    backup_service.mark_exported()
    filename = f"netloom_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
    return Response(
        content=content,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/backup/import")
def import_backup(
    file: UploadFile,
    _: User = Depends(require_admin),
):
    """Restore a backup zip: validated, with a safety copy of the current database first."""
    import os
    import tempfile

    _require_backup_support()
    if not (file.filename or "").endswith(".zip"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only .zip files are supported")
    with tempfile.NamedTemporaryFile(delete=False, suffix=".zip") as tmp:
        shutil.copyfileobj(file.file, tmp)
        tmp_path = tmp.name
    try:
        safety = backup_service.restore(Path(tmp_path))
    except backup_service.BackupError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Restore failed: {e}")
    finally:
        os.unlink(tmp_path)
    return {
        "message": "Backup restored successfully",
        "previous_database": safety,
        "note": "Las variables de entorno (.env) del backup no se restauran: copialas a mano si cambiaron. "
                "Reiniciá NetLoom para aplicar la configuración restaurada.",
    }


# ============================================================================
# TLS/HTTPS Configuration Endpoints
# ============================================================================

@router.get("/tls", response_model=TLSConfigResponse)
def get_tls_config(
    _: User = Depends(require_admin),
):
    """Get current TLS/HTTPS configuration."""
    from pathlib import Path as PathLib
    
    cert_path = PathLib(settings.tls_cert_path)
    key_path = PathLib(settings.tls_key_path)
    
    return TLSConfigResponse(
        tls_enabled=settings.tls_enabled,
        tls_cert_path=settings.tls_cert_path,
        tls_key_path=settings.tls_key_path,
        tls_host=settings.tls_host,
        tls_port=settings.tls_port,
        http_port=settings.http_port,
        tls_auto_generate=settings.tls_auto_generate,
        tls_cert_days=settings.tls_cert_days,
        tls_country=settings.tls_country,
        tls_state=settings.tls_state,
        tls_locality=settings.tls_locality,
        tls_organization=settings.tls_organization,
        tls_common_name=settings.tls_common_name,
        cert_exists=cert_path.exists(),
        key_exists=key_path.exists(),
    )


@router.put("/tls", response_model=TLSConfigResponse)
def update_tls_config(
    body: TLSConfigUpdate,
    _: User = Depends(require_admin),
):
    """
    Update TLS/HTTPS configuration.
    
    Note: Changes require a container restart to take effect.
    """
    from pathlib import Path as PathLib
    
    # Update settings in memory (will persist via env vars or config file)
    update_data = body.model_dump(exclude_none=True)
    for key, value in update_data.items():
        if hasattr(settings, key):
            setattr(settings, key, value)
    
    cert_path = PathLib(settings.tls_cert_path)
    key_path = PathLib(settings.tls_key_path)
    
    return TLSConfigResponse(
        tls_enabled=settings.tls_enabled,
        tls_cert_path=settings.tls_cert_path,
        tls_key_path=settings.tls_key_path,
        tls_host=settings.tls_host,
        tls_port=settings.tls_port,
        http_port=settings.http_port,
        tls_auto_generate=settings.tls_auto_generate,
        tls_cert_days=settings.tls_cert_days,
        tls_country=settings.tls_country,
        tls_state=settings.tls_state,
        tls_locality=settings.tls_locality,
        tls_organization=settings.tls_organization,
        tls_common_name=settings.tls_common_name,
        cert_exists=cert_path.exists(),
        key_exists=key_path.exists(),
    )


@router.post("/tls/regenerate-cert", response_model=TLSRegenerateCertResponse)
def regenerate_tls_cert(
    _: User = Depends(require_admin),
):
    """
    Regenerate self-signed TLS certificate.
    
    This will create a new self-signed certificate with the current settings.
    Requires container restart to take effect.
    """
    from app.utils.tls_cert_generator import generate_self_signed_cert
    
    try:
        cert_path, key_path = generate_self_signed_cert(
            cert_path=settings.tls_cert_path,
            key_path=settings.tls_key_path,
            country=settings.tls_country,
            state=settings.tls_state,
            locality=settings.tls_locality,
            organization=settings.tls_organization,
            common_name=settings.tls_common_name,
            days_valid=settings.tls_cert_days,
        )
        
        return TLSRegenerateCertResponse(
            message="TLS certificate regenerated successfully. Restart container to apply.",
            cert_path=cert_path,
            key_path=key_path,
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to regenerate certificate: {str(e)}",
        )


# ============================================================================
# Directory sync with AD (docs/superpowers/specs/2026-12-15-sync-directorio-design.md)
# ============================================================================


class DirectorySyncSettings(BaseModel):
    enabled: bool
    interval_minutes: int
    last_at: datetime | None = None
    last_result: dict | None = None


class DirectorySyncUpdate(BaseModel):
    enabled: bool | None = None
    interval_minutes: int | None = Field(default=None, ge=15, le=1440)


def _directory_sync(cfg: ServerConfig) -> DirectorySyncSettings:
    from app.services import directory_sync_service
    return DirectorySyncSettings(enabled=bool(cfg.ad_sync_enabled), interval_minutes=cfg.ad_sync_interval_minutes or 60,
                                 last_at=cfg.ad_sync_last_at, last_result=directory_sync_service.last_result(cfg))


def _server_cfg(db: Session) -> ServerConfig:
    cfg = db.query(ServerConfig).first()
    if not cfg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not initialised")
    return cfg


@router.get("/directory-sync", response_model=DirectorySyncSettings)
def get_directory_sync(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return _directory_sync(_server_cfg(db))


@router.put("/directory-sync", response_model=DirectorySyncSettings)
def update_directory_sync(body: DirectorySyncUpdate, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    cfg = _server_cfg(db)
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    if "enabled" in changes:
        cfg.ad_sync_enabled = changes["enabled"]
    if "interval_minutes" in changes:
        cfg.ad_sync_interval_minutes = changes["interval_minutes"]
    db.commit()
    audit_log(db, "directory.sync.settings", user_id=admin.id, details=changes)
    return _directory_sync(cfg)


@router.post("/directory-sync/run")
def run_directory_sync(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Sync now (same rules and brake as the periodic run)."""
    from dataclasses import asdict

    from app.services import directory_sync_service
    cfg = _server_cfg(db)
    if not cfg.ad_enabled:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Active Directory no está habilitado")
    return asdict(directory_sync_service.run(db))


# ============================================================================
# Active Directory Configuration Endpoints
# ============================================================================


@router.get("/ad", response_model=ADConfigResponse)
def get_ad_config(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Get current Active Directory configuration."""
    cfg = db.query(ServerConfig).first()
    if not cfg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not initialised")

    return ADConfigResponse(
        ad_enabled=cfg.ad_enabled,
        ad_server=cfg.ad_server,
        ad_server_backup=cfg.ad_server_backup,
        ad_base_dn=cfg.ad_base_dn,
        ad_bind_dn=cfg.ad_bind_dn,
        ad_user_filter=cfg.ad_user_filter,
        ad_group_filter=cfg.ad_group_filter,
        ad_use_ssl=cfg.ad_use_ssl,
        ad_require_membership=cfg.ad_require_membership,
    )


@router.put("/ad", response_model=ADConfigResponse)
def update_ad_config(
    body: ADConfigUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Update Active Directory configuration."""
    cfg = db.query(ServerConfig).first()
    if not cfg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not initialised")

    update_data = body.model_dump(exclude_unset=True)

    password_value = update_data.pop("ad_bind_password", None)
    if password_value:
        cfg.ad_bind_password = ad_service._encrypt_password(password_value)

    for key, value in update_data.items():
        if hasattr(cfg, key):
            if value == "":
                value = None
            setattr(cfg, key, value)

    db.commit()
    db.refresh(cfg)

    return ADConfigResponse(
        ad_enabled=cfg.ad_enabled,
        ad_server=cfg.ad_server,
        ad_server_backup=cfg.ad_server_backup,
        ad_base_dn=cfg.ad_base_dn,
        ad_bind_dn=cfg.ad_bind_dn,
        ad_user_filter=cfg.ad_user_filter,
        ad_group_filter=cfg.ad_group_filter,
        ad_use_ssl=cfg.ad_use_ssl,
        ad_require_membership=cfg.ad_require_membership,
    )


@router.post("/ad/test-connection")
def test_ad_connection(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Test connection to Active Directory server."""
    result = ad_service.test_ad_connection(db)
    return result


@router.get("/ad/groups", response_model=ADGroupsFromADResponse)
def get_ad_groups_from_server(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Get list of groups from Active Directory server."""
    groups = ad_service.get_ad_groups(db)
    return ADGroupsFromADResponse(groups=groups)


def _mapping_response(db: Session, m: ADGroupMapping) -> ADGroupMappingResponse:
    from app.models.organization import Organization

    group = db.get(PeerGroup, m.netloom_group_id)
    org = db.get(Organization, m.org_id) if m.org_id is not None else None
    return ADGroupMappingResponse(
        id=m.id,
        ad_group_dn=m.ad_group_dn,
        ad_group_name=m.ad_group_name,
        netloom_group_id=m.netloom_group_id,
        netloom_group_name=group.name if group else None,
        enabled=m.enabled,
        priority=m.priority,
        org_id=m.org_id,
        org_name=org.name if org else None,
    )


def _check_mapping(db: Session, netloom_group_id: int, org_id: int | None) -> None:
    try:
        ad_mapping_service.validate_mapping_org(db, netloom_group_id, org_id)
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e))


@router.get("/ad/group-mappings", response_model=list[ADGroupMappingResponse])
def get_ad_group_mappings(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Get all AD to NetLoom group mappings."""
    return [_mapping_response(db, m) for m in ad_mapping_service.get_ad_group_mappings(db)]


@router.post("/ad/group-mappings", response_model=ADGroupMappingResponse)
def create_ad_group_mapping(
    body: ADGroupMappingCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Create a new AD to NetLoom group mapping."""
    _check_mapping(db, body.netloom_group_id, body.org_id)
    mapping = ad_mapping_service.create_ad_group_mapping(
        db,
        ad_group_dn=body.ad_group_dn,
        ad_group_name=body.ad_group_name,
        netloom_group_id=body.netloom_group_id,
        enabled=body.enabled,
        priority=body.priority,
        org_id=body.org_id,
    )
    return _mapping_response(db, mapping)


@router.post("/ad/group-mappings/bulk", response_model=list[ADGroupMappingResponse])
def bulk_create_ad_group_mappings(
    body: ADGroupMappingBulkCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Create multiple AD to NetLoom group mappings at once."""
    for m in body.mappings:
        _check_mapping(db, m.netloom_group_id, m.org_id)
    mappings_data = [m.model_dump() for m in body.mappings]
    mappings = ad_mapping_service.bulk_create_ad_group_mappings(db, mappings_data)
    return [_mapping_response(db, m) for m in mappings]


@router.patch("/ad/group-mappings/{mapping_id}", response_model=ADGroupMappingResponse)
def update_ad_group_mapping(
    mapping_id: int,
    body: ADGroupMappingUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Update an existing AD to NetLoom group mapping."""
    current = ad_mapping_service.get_ad_group_mapping(db, mapping_id)
    if not current:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mapping not found")
    org_given = "org_id" in body.model_fields_set
    _check_mapping(db, body.netloom_group_id or current.netloom_group_id,
                   body.org_id if org_given else current.org_id)
    extra = {"org_id": body.org_id} if org_given else {}
    mapping = ad_mapping_service.update_ad_group_mapping(
        db,
        mapping_id,
        netloom_group_id=body.netloom_group_id,
        enabled=body.enabled,
        priority=body.priority,
        **extra,
    )
    return _mapping_response(db, mapping)


@router.delete("/ad/group-mappings/{mapping_id}")
def delete_ad_group_mapping(
    mapping_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Delete an AD to NetLoom group mapping."""
    success = ad_mapping_service.delete_ad_group_mapping(db, mapping_id)
    if not success:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mapping not found")
    return {"message": "Mapping deleted successfully"}
