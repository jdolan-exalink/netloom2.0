"""Gateways (sites that route LANs, the internet exit) and the internal DNS."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import current_org, require_admin
from app.models.organization import DEFAULT_ORG_ID
from app.services.tenancy import OrgScope, get_scoped_or_404, scoped
from app.models.dns_forward import DnsForward
from app.models.dns_record import DnsRecord
from app.models.group import PeerGroup
from app.models.network import Network
from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.models.user import User
from app.schemas.gateways import (
    DnsForwardCreate, DnsForwardOut, DnsForwardUpdate, DnsRecordCreate, DnsRecordOut, DnsSettings, DnsSettingsUpdate, ExitCandidate, ExitUpdate,
    GatewayNetwork, GatewaysResponse, SiteGateway,
)
from app.services import dns_service, exit_service, wg_service
from app.services.audit_service import log as audit_log

router = APIRouter(tags=["gateways"])
FRESH = 180


def _cfg(db: Session) -> ServerConfig:
    cfg = db.query(ServerConfig).first()
    if not cfg:
        raise HTTPException(409, "El servidor todavía no está configurado")
    return cfg


def _online(db: Session) -> set[str]:
    try:
        statuses = wg_service.get_peer_statuses()
    except Exception:  # noqa: BLE001 — no wg here: nobody is online
        return set()
    now = datetime.now(timezone.utc).timestamp()
    return {key for key, st in statuses.items() if st.last_handshake and now - st.last_handshake < FRESH}


def _apply(db: Session) -> None:
    try:
        wg_service.apply_config(db)
    except Exception as e:  # noqa: BLE001 — saved; the next apply retries
        raise HTTPException(503, f"Guardado, pero no se pudo aplicar en WireGuard: {e}") from e


@router.get("/api/gateways", response_model=GatewaysResponse)
def gateways(db: Session = Depends(get_db), _: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    cfg = _cfg(db)
    online = _online(db)
    peers = scoped(db.query(Peer), Peer, org).filter(
        Peer.peer_type != "server", Peer.revoked_at.is_(None)).order_by(Peer.name).all()
    nets = scoped(db.query(Network), Network, org).all()
    sites = []
    for p in peers:
        if p.peer_type != "branch_office":
            continue
        subnets = exit_service.remote_subnets(p)
        owned = [n for n in nets if n.peer_id == p.id or n.subnet in subnets]
        sites.append(SiteGateway(
            peer_id=p.id, name=p.name, address=p.assigned_ip, online=p.public_key in online, subnets=subnets,
            networks=[GatewayNetwork(id=n.id, name=n.name, subnet=n.subnet) for n in owned],
        ))
    # The internet exit is a global setting (superadmins): organization admins only see it
    # when the exit device is one of theirs.
    candidates = [ExitCandidate(peer_id=p.id, name=p.name, peer_type=p.peer_type, online=p.public_key in online)
                  for p in peers if p.is_enabled and p.overlay_id is None] if org.is_superadmin else []
    exit_peer_id = cfg.exit_peer_id if org.is_superadmin or cfg.exit_peer_id in {p.id for p in peers} else None
    return GatewaysResponse(sites=sites, exit_peer_id=exit_peer_id, exit_candidates=candidates)


@router.put("/api/gateways/exit", response_model=GatewaysResponse)
def set_exit(body: ExitUpdate, db: Session = Depends(get_db), admin: User = Depends(require_admin),
             org: OrgScope = Depends(current_org)):
    cfg = _cfg(db)
    if body.peer_id is not None:
        peer = db.get(Peer, body.peer_id)
        if not peer or peer.peer_type == "server" or peer.revoked_at is not None:
            raise HTTPException(404, "Equipo no encontrado")
        if not peer.is_enabled:
            raise HTTPException(409, "El equipo está deshabilitado")
        if peer.overlay_id is not None:
            raise HTTPException(409, "La salida a internet sólo puede ser un equipo de la red VPN principal")
    before = cfg.exit_peer_id
    cfg.exit_peer_id = body.peer_id
    db.commit()
    audit_log(db, "gateway.exit", user_id=admin.id, target_type="peer", target_id=body.peer_id,
              details={"before": before, "after": body.peer_id})
    _apply(db)
    return gateways(db, admin, org)


def _dns_settings(cfg: ServerConfig) -> DnsSettings:
    return DnsSettings(enabled=cfg.dns_enabled, domain=dns_service.domain_of(cfg), upstream=cfg.dns_upstream,
                       hub_ip=dns_service.hub_ip(cfg))


@router.get("/api/dns", response_model=DnsSettings)
def dns_settings(db: Session = Depends(get_db), _: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    return _dns_settings(_cfg(db))


@router.put("/api/dns", response_model=DnsSettings)
def update_dns(body: DnsSettingsUpdate, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    cfg = _cfg(db)
    changes = body.model_dump(exclude_unset=True)
    if "enabled" in changes:
        cfg.dns_enabled = bool(changes["enabled"])
    if "domain" in changes:
        cfg.vpn_domain = changes["domain"]
    if "upstream" in changes:
        cfg.dns_upstream = changes["upstream"]
    db.commit()
    audit_log(db, "dns.settings", user_id=admin.id, details=changes)
    from app import dns
    dns.start_from_db()  # wg0 starts when turned on; overlay listeners follow the switch
    _apply(db)  # device configs carry the new DNS line
    return _dns_settings(cfg)


@router.get("/api/dns/records", response_model=list[DnsRecordOut])
def records(db: Session = Depends(get_db), _: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    # wg0 publishes the Default organization; each extra overlay publishes its own peers and its
    # organization's records (docs/MULTITENANT.md, docs/MULTI-NETWORK.md).
    org_id = DEFAULT_ORG_ID if org.org_id is None else org.org_id
    custom_rows = db.query(DnsRecord).filter(DnsRecord.org_id == org_id).all()
    out, seen = [], set()
    for zone in dns_service.org_zones(db, org_id):
        custom = {f"{r.name}.{zone.domain}": r for r in custom_rows}
        for fqdn, addresses in zone.names.items():
            name = fqdn[: -len(zone.domain) - 1]
            rec = custom.get(fqdn)
            for a in addresses:
                if (fqdn, a) in seen:  # a custom record shows up in every zone of the organization
                    continue
                seen.add((fqdn, a))
                mine = rec is not None and rec.address == a
                out.append(DnsRecordOut(id=rec.id if mine else None, name=name, fqdn=fqdn, address=a,
                                        source="custom" if mine else ("hub" if name == "hub" else "device")))
    return out


@router.post("/api/dns/records", response_model=DnsRecordOut, status_code=201)
def add_record(body: DnsRecordCreate, db: Session = Depends(get_db), admin: User = Depends(require_admin),
               org: OrgScope = Depends(current_org)):
    target = org.target()
    zones = dns_service.org_zones(db, target)
    if not zones:  # neither Default (wg0) nor the owner of an overlay: no listener would publish it
        raise HTTPException(409, "El DNS interno sólo publica nombres de la organización Default o de sus redes VPN")
    cfg = _cfg(db)
    domain = dns_service.domain_of(cfg)
    if db.query(DnsRecord).filter(DnsRecord.name == body.name).first() or any(
            f"{body.name}.{domain}" in z.names for z in zones):
        raise HTTPException(409, "Ese nombre ya existe")
    rec = DnsRecord(name=body.name, address=body.address, org_id=target)
    db.add(rec)
    db.commit()
    audit_log(db, "dns.record.create", user_id=admin.id, target_type="dns_record", target_id=rec.id,
              details={"name": rec.name, "address": rec.address})
    return DnsRecordOut(id=rec.id, name=rec.name, fqdn=f"{rec.name}.{domain}", address=rec.address, source="custom")


@router.delete("/api/dns/records/{record_id}", status_code=204)
def delete_record(record_id: int, db: Session = Depends(get_db), admin: User = Depends(require_admin),
                  org: OrgScope = Depends(current_org)):
    rec = get_scoped_or_404(db, DnsRecord, record_id, org, "Registro no encontrado")
    db.delete(rec)
    db.commit()
    audit_log(db, "dns.record.delete", user_id=admin.id, target_type="dns_record", target_id=record_id,
              details={"name": rec.name, "address": rec.address})


# ── Split DNS: per-domain forwarding (docs/superpowers/specs/2026-12-15-split-dns-design.md) ──

def _forward_out(f: DnsForward) -> DnsForwardOut:
    import json
    return DnsForwardOut(id=f.id, domain=f.domain, servers=[s for s in f.servers.split(",") if s],
                         group_ids=json.loads(f.group_ids or "[]"), enabled=bool(f.enabled))


def _check_forward_servers(db: Session, servers: list[str], org_id: int, org: OrgScope) -> None:
    """Never the hub itself (loop). An organization admin may only point at its own networks:
    otherwise the hub would query another tenant's DNS on its behalf."""
    import ipaddress
    for s in servers:
        if problem := dns_service.forward_server_problem(db, s):
            raise HTTPException(422, problem)
    if org.is_superadmin:
        return
    own = [ipaddress.ip_network(n.subnet, strict=False) for n in db.query(Network).filter(Network.org_id == org_id)]
    for s in servers:
        ip = ipaddress.ip_address(s)
        if not any(ip in n for n in own if n.version == ip.version):
            raise HTTPException(422, f"«{s}» no está en una red de la organización")


def _check_forward_groups(db: Session, group_ids: list[int], org_id: int) -> list[int]:
    ids = sorted(set(group_ids))
    if ids and db.query(PeerGroup).filter(PeerGroup.id.in_(ids), PeerGroup.org_id == org_id).count() != len(ids):
        raise HTTPException(422, "Grupo no encontrado")
    return ids


@router.get("/api/dns/forwards", response_model=list[DnsForwardOut])
def forwards(db: Session = Depends(get_db), _: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    return [_forward_out(f) for f in scoped(db.query(DnsForward), DnsForward, org).order_by(DnsForward.domain).all()]


@router.post("/api/dns/forwards", response_model=DnsForwardOut, status_code=201)
def add_forward(body: DnsForwardCreate, db: Session = Depends(get_db), admin: User = Depends(require_admin),
                org: OrgScope = Depends(current_org)):
    import json
    target = org.target()
    domain = dns_service.domain_of(_cfg(db))
    if body.domain == domain or body.domain.endswith("." + domain):
        raise HTTPException(422, f"El dominio no puede ser «{domain}» (el de la VPN) ni estar dentro de él")
    if not dns_service.org_zones(db, target):  # neither Default (wg0) nor the owner of a VPN network
        raise HTTPException(409, "El DNS interno sólo atiende a la organización Default o a las que tienen su red VPN")
    _check_forward_servers(db, body.servers, target, org)
    groups = _check_forward_groups(db, body.group_ids, target)
    if db.query(DnsForward).filter(DnsForward.org_id == target, DnsForward.domain == body.domain).first():
        raise HTTPException(409, "Ya hay un reenvío para ese dominio")
    f = DnsForward(org_id=target, domain=body.domain, servers=",".join(body.servers), group_ids=json.dumps(groups),
                   enabled=body.enabled)
    db.add(f)
    db.commit()
    audit_log(db, "dns.forward.create", user_id=admin.id, target_type="dns_forward", target_id=f.id,
              details={"domain": f.domain, "servers": body.servers, "group_ids": groups})
    return _forward_out(f)


@router.patch("/api/dns/forwards/{forward_id}", response_model=DnsForwardOut)
def update_forward(forward_id: int, body: DnsForwardUpdate, db: Session = Depends(get_db),
                   admin: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    import json
    f = get_scoped_or_404(db, DnsForward, forward_id, org, "Reenvío no encontrado")
    changes = body.model_dump(exclude_unset=True)
    if changes.get("servers") is not None:
        _check_forward_servers(db, changes["servers"], f.org_id, org)
        f.servers = ",".join(changes["servers"])
    if changes.get("group_ids") is not None:
        changes["group_ids"] = _check_forward_groups(db, changes["group_ids"], f.org_id)
        f.group_ids = json.dumps(changes["group_ids"])
    if changes.get("enabled") is not None:
        f.enabled = changes["enabled"]
    db.commit()
    audit_log(db, "dns.forward.update", user_id=admin.id, target_type="dns_forward", target_id=f.id,
              details={"domain": f.domain, **changes})
    return _forward_out(f)


@router.delete("/api/dns/forwards/{forward_id}", status_code=204)
def delete_forward(forward_id: int, db: Session = Depends(get_db), admin: User = Depends(require_admin),
                   org: OrgScope = Depends(current_org)):
    f = get_scoped_or_404(db, DnsForward, forward_id, org, "Reenvío no encontrado")
    db.delete(f)
    db.commit()
    audit_log(db, "dns.forward.delete", user_id=admin.id, target_type="dns_forward", target_id=forward_id,
              details={"domain": f.domain})
