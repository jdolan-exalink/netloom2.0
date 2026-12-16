from datetime import datetime
import json
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.utils.ip_utils import is_valid_cidr


class RoadWarriorCreate(BaseModel):
    name: str
    device_type: Literal["laptop", "ios", "android", "server", "user"] = "laptop"
    tunnel_mode: Literal["full", "split"] = "split"
    network_id: int | None = None
    dns: str | None = None
    group_ids: list[int] = []
    persistent_keepalive: int = 25
    # Extra VPN network (overlay) to join; None: the default network (wg0).
    overlay_id: int | None = None
    # Optional local login account for a normal (non-AD) user. Existing usernames are linked.
    username: str | None = Field(None, min_length=3, max_length=50, pattern=r"^[a-zA-Z0-9_-]+$")
    password: str | None = Field(None, min_length=8, max_length=128)


class BranchOfficeCreate(BaseModel):
    name: str
    device_type: Literal["router", "server"] = "router"
    network_id: int | None = None
    remote_subnets: list[str]
    dns: str | None = None
    group_ids: list[int] = []
    persistent_keepalive: int = 25
    overlay_id: int | None = None

    @field_validator("remote_subnets")
    @classmethod
    def validate_subnets(cls, v: list[str]) -> list[str]:
        for cidr in v:
            if not is_valid_cidr(cidr):
                raise ValueError(f"Invalid CIDR: {cidr}")
        return v


class PeerUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    device_type: str | None = None
    network_id: int | None = None
    dns: str | None = None
    persistent_keepalive: int | None = None
    tunnel_mode: Literal["full", "split"] | None = None
    remote_subnets: list[str] | None = None
    # Move to another VPN network (null: the default one). Re-addresses the device.
    overlay_id: int | None = None
    # Link (or create) the local login account that owns this device.
    username: str | None = Field(None, min_length=3, max_length=50, pattern=r"^[a-zA-Z0-9_-]+$")
    password: str | None = Field(None, min_length=8, max_length=128)

    @field_validator("remote_subnets")
    @classmethod
    def validate_subnets(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return v
        for cidr in v:
            if not is_valid_cidr(cidr):
                raise ValueError(f"Invalid CIDR: {cidr}")
        return v


class PeerOverrideCreate(BaseModel):
    network_id: int
    action: Literal["allow", "deny"]
    reason: str | None = None


class ConfigAppliedRequest(BaseModel):
    revision: int


def _utc_iso(dt):
    """DB datetimes are stored in UTC but SQLite returns them naive: always send an explicit offset."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        from datetime import timezone
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _mdm(peer, db) -> list[dict]:
    """What the MDM/EDR integrations say about this device (docs/MDM-EDR.md)."""
    from app.services import mdm_service, posture_service
    if db is None or getattr(peer, "peer_type", None) != "roadwarrior" or not mdm_service.any_enabled(db):
        return []
    return mdm_service.verdicts(db, posture_service._report(peer))


def _checks(peer, db, by_org=None) -> list[dict]:
    """Per-rule posture checks: what each one of the organization made of this device."""
    if db is None or getattr(peer, "peer_type", None) != "roadwarrior":
        return []
    from app.services.posture_check_service import results_for
    return results_for(db, peer, by_org)


def _source_fields(peer) -> dict:
    """Where the device's traffic comes from (location / network posture checks)."""
    ip = getattr(peer, "public_ip", None)
    if getattr(peer, "peer_type", None) != "roadwarrior" or not ip:
        return {}
    from app.services import geoip_service, posture_service
    at = getattr(peer, "public_ip_at", None)
    stale = posture_service.source_of(peer).reason == "stale"
    return {
        "posture_public_ip_stale": stale,
        "posture_public_ip": ip,
        "posture_public_ip_source": getattr(peer, "public_ip_source", None),
        "posture_public_ip_at": _utc_iso(at) if at else None,
        "posture_country": geoip_service.lookup(ip)[0],
    }


def _posture_fields(peer, db, posture_checks=None) -> dict:
    from app.services import posture_service

    cfg = None
    if db is not None:
        from app.models.server_config import ServerConfig
        cfg = db.query(ServerConfig).first()
    reported = getattr(peer, "posture_reported_at", None)
    return {
        "posture_status": getattr(peer, "posture_status", None),
        "posture_failures": posture_service.failures_of(peer),
        "posture_report": posture_service._report(peer),
        "posture_reported_at": _utc_iso(reported) if reported else None,
        "posture_exempt": bool(getattr(peer, "posture_exempt", False)),
        "posture_quarantined": posture_service.quarantined(cfg, peer),
        "posture_mdm": _mdm(peer, db),
        "posture_checks": _checks(peer, db, posture_checks),
        **_source_fields(peer),
    }


def _session_fields(peer, db) -> dict:
    """Session expiry (session_expiry_service): does it apply, when it started and ends, expired?"""
    from app.services import session_expiry_service as sx

    cfg = None
    if db is not None:
        from app.models.server_config import ServerConfig
        cfg = db.query(ServerConfig).first()
    exempt = bool(getattr(peer, "session_expiry_exempt", False))
    try:
        applies = sx.enabled(cfg) and sx.applies(peer)
    except AttributeError:  # a partial object (tests, previews)
        applies = False
    return {
        "session_expiry_applies": applies,
        "session_started_at": _utc_iso(getattr(peer, "session_started_at", None)),
        "session_expires_at": _utc_iso(sx.expires_at(cfg, peer)) if applies else None,
        "session_expired": bool(applies and getattr(peer, "session_expired", False)),
        "session_expiry_exempt": exempt,
    }


class PeerResponse(BaseModel):
    id: int
    org_id: int = 1
    name: str
    peer_type: str
    device_type: str | None
    os: str | None = None
    client_version: str | None = None
    pq_protected: bool = False  # the hub tunnel uses a preshared key delivered over post-quantum TLS
    description: str | None = None
    public_key: str
    key_source: str = "server"
    key_rotated_at: datetime | None = None
    assigned_ip: str
    network_id: int | None
    overlay_id: int | None = None
    overlay_name: str | None = None
    tunnel_mode: str
    remote_subnets: list[str]
    dns: str | None
    persistent_keepalive: int
    is_enabled: bool
    approval_status: str = "approved"
    pending_public_key: str | None = None
    # Device posture (people's devices): the last self-report and what the hub made of it.
    posture_status: str | None = None
    posture_failures: list[dict] = []
    posture_report: dict | None = None
    posture_reported_at: str | None = None
    posture_exempt: bool = False
    posture_quarantined: bool = False
    posture_mdm: list[dict] = []  # MDM/EDR verdicts (docs/MDM-EDR.md)
    # Session expiry: applies = the setting is on and this is a person's device, not exempt.
    session_expiry_applies: bool = False
    session_started_at: str | None = None
    session_expires_at: str | None = None
    session_expired: bool = False
    session_expiry_exempt: bool = False
    posture_checks: list[dict] = []  # per-rule posture checks: [{id, name, status, failures}]
    # The public source IP the hub sees (WireGuard endpoint or heartbeat) and its GeoIP country.
    posture_public_ip: str | None = None
    posture_public_ip_source: str | None = None  # wireguard | api
    posture_public_ip_at: str | None = None
    posture_country: str | None = None
    posture_public_ip_stale: bool = False  # last seen too long ago: location / network checks fail
    is_system: bool = False
    group_ids: list[int] = []
    created_at: str
    updated_at: str
    revoked_at: str | None
    is_online: bool = False
    sync_status: str = "green"  # green = applied, yellow = pending, red = error
    config_revision: int = 0
    applied_config_revision: int | None = None
    last_config_downloaded_at: str | None = None
    last_config_applied_at: str | None = None
    sync_message: str = ""
    # Last contact with the client API (managed clients only) and last WireGuard handshake (epoch s, 0 = never).
    last_seen_at: str | None = None
    last_handshake: int = 0
    owner: str | None = None
    # Traffic over the last 24 hourly rollups (GET /api/peers only; None elsewhere).
    rx_24h: int | None = None
    tx_24h: int | None = None

    model_config = {"from_attributes": True}

    @classmethod
    def from_orm_peer(cls, peer, db=None, wg_status=None, posture_checks=None) -> "PeerResponse":
        """``posture_checks``: preloaded ``posture_check_service.checks_by_org`` (lists)."""
        remote = json.loads(peer.remote_subnets) if peer.remote_subnets else []
        group_ids: list[int] = []
        if db is not None:
            from app.models.group import PeerGroupMember
            memberships = db.query(PeerGroupMember).filter(
                PeerGroupMember.peer_id == peer.id
            ).all()
            group_ids = [m.group_id for m in memberships]

        is_online = False
        from app.services.sync_service import sync_state
        sync_status, sync_message = sync_state(peer)
        if wg_status:
            is_online = wg_status.is_online

        return cls(
            id=peer.id,
            org_id=getattr(peer, "org_id", None) or 1,
            name=peer.name,
            peer_type=peer.peer_type,
            device_type=peer.device_type,
            os=getattr(peer, 'os', None),
            client_version=getattr(peer, 'client_version', None),
            pq_protected=bool(getattr(peer, 'psk_capable', False) and getattr(peer, 'preshared_key', None)),
            description=getattr(peer, 'description', None),
            public_key=peer.public_key,
            key_source=getattr(peer, "key_source", "server") or "server",
            key_rotated_at=getattr(peer, "key_rotated_at", None),
            assigned_ip=peer.assigned_ip,
            network_id=peer.network_id,
            overlay_id=getattr(peer, "overlay_id", None),
            overlay_name=peer.overlay.name if getattr(peer, "overlay", None) is not None else None,
            tunnel_mode=peer.tunnel_mode,
            remote_subnets=remote,
            dns=peer.dns,
            persistent_keepalive=peer.persistent_keepalive,
            is_enabled=peer.is_enabled,
            approval_status=getattr(peer, "approval_status", None) or "approved",
            pending_public_key=getattr(peer, "pending_public_key", None),
            **_posture_fields(peer, db, posture_checks),
            **_session_fields(peer, db),
            is_system=getattr(peer, 'is_system', False),
            group_ids=group_ids,
            created_at=_utc_iso(peer.created_at),
            updated_at=_utc_iso(peer.updated_at),
            revoked_at=_utc_iso(peer.revoked_at),
            is_online=is_online,
            sync_status=sync_status,
            sync_message=sync_message,
            config_revision=peer.config_revision,
            applied_config_revision=peer.applied_config_revision,
            last_config_downloaded_at=_utc_iso(peer.last_config_downloaded_at),
            last_config_applied_at=_utc_iso(peer.last_config_applied_at),
            last_seen_at=_utc_iso(getattr(peer, "last_seen_at", None)),
            last_handshake=int(getattr(wg_status, "last_handshake", 0) or 0) if wg_status else 0,
            owner=peer.user.username if getattr(peer, "user", None) else None,
        )


class PeerPermissionSummary(BaseModel):
    group_policies: list[dict]
    overrides: list[dict]
    final_cidrs: list[str]
