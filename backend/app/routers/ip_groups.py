from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import current_org, require_admin
from app.services.tenancy import OrgScope, get_scoped_or_404, scoped
from app.models.ip_group import IpGroup, IpGroupDomain, IpGroupEntry
from app.models.network import Network
from app.models.user import User
from app.schemas.ip_group import (
    IpGroupCreate,
    IpGroupDomainCreate,
    IpGroupDomainResponse,
    IpGroupDomainUpdate,
    IpGroupEntryCreate,
    IpGroupEntryResponse,
    IpGroupEntryUpdate,
    IpGroupResponse,
    IpGroupUpdate,
)

from app.services.audit_service import log as audit_log

router = APIRouter(prefix="/api/ip-groups", tags=["ip-groups"])


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _utc(dt: datetime | None) -> datetime | None:
    """Stored as naive UTC; answered with its zone so the panel shows local time."""
    return dt.replace(tzinfo=timezone.utc) if dt is not None and dt.tzinfo is None else dt


def _apply_instant(db: Session) -> None:
    from app.services.sync_service import apply_permission_changes
    apply_permission_changes(db)


def _entry_response(entry: IpGroupEntry) -> IpGroupEntryResponse:
    return IpGroupEntryResponse(
        id=entry.id,
        ip_group_id=entry.ip_group_id,
        ip_address=entry.ip_address,
        protocol=entry.protocol,
        port_start=entry.port_start,
        port_end=entry.port_end,
        port_label=entry.port_label,
        label=entry.label,
        created_at=entry.created_at,
    )


def _domain_response(domain: IpGroupDomain) -> IpGroupDomainResponse:
    return IpGroupDomainResponse(
        id=domain.id,
        ip_group_id=domain.ip_group_id,
        name=domain.name,
        wildcard=domain.wildcard,
        protocol=domain.protocol,
        port_start=domain.port_start,
        port_end=domain.port_end,
        port_label=domain.port_label,
        label=domain.label,
        resolved_ips=domain.ips,
        resolved_at=_utc(domain.resolved_at),
        last_attempt_at=_utc(domain.last_attempt_at),
        next_resolve_at=_utc(domain.next_resolve_at),
        last_error=domain.last_error,
        trust_public_private=bool(domain.trust_public_private),
        dropped=domain.dropped,
        created_at=_utc(domain.created_at),
    )


def _group_response(group: IpGroup) -> IpGroupResponse:
    return IpGroupResponse(
        id=group.id,
        org_id=group.org_id,
        name=group.name,
        network_id=group.network_id,
        network_name=group.network.name if group.network else None,
        subnet=group.network.subnet if group.network else None,
        description=group.description,
        entry_count=len(group.entries),
        entries=[_entry_response(e) for e in group.entries],
        domain_count=len(group.domains),
        domains=[_domain_response(d) for d in group.domains],
        created_at=group.created_at,
        updated_at=group.updated_at,
    )


def _find_duplicate(db: Session, ip_group_id: int, data: IpGroupEntryCreate, exclude_id: int | None = None) -> bool:
    query = db.query(IpGroupEntry).filter(
        IpGroupEntry.ip_group_id == ip_group_id,
        IpGroupEntry.ip_address == data.ip_address,
        IpGroupEntry.protocol == data.protocol,
        IpGroupEntry.port_start == data.port_start,
        IpGroupEntry.port_end == data.port_end,
    )
    if exclude_id is not None:
        query = query.filter(IpGroupEntry.id != exclude_id)
    return query.first() is not None


def _domain_key(data: IpGroupDomainCreate) -> tuple:
    return (data.name, data.protocol, data.port_start, data.port_end)


def _check_domain(db: Session, ip_group_id: int, data: IpGroupDomainCreate) -> None:
    """Names inside the VPN domain are the hub's own; the same destination only once."""
    from app.models.server_config import ServerConfig
    from app.services.dns_service import domain_of

    vpn = domain_of(db.query(ServerConfig).first())
    bare = data.name[2:] if data.name.startswith("*.") else data.name
    if bare == vpn or bare.endswith("." + vpn):
        raise HTTPException(status_code=422, detail=f"Los nombres de «{vpn}» (el dominio de la VPN) ya los resuelve el hub")
    duplicate = db.query(IpGroupDomain).filter(
        IpGroupDomain.ip_group_id == ip_group_id,
        IpGroupDomain.name == data.name,
        IpGroupDomain.protocol == data.protocol,
        IpGroupDomain.port_start == data.port_start,
        IpGroupDomain.port_end == data.port_end,
    ).first()
    if duplicate is not None:
        raise HTTPException(status_code=400, detail=f"{data.name} ya está en este recurso")


def _domain_payload(data: IpGroupDomainCreate, ip_group_id: int) -> IpGroupDomain:
    # next_resolve_at NULL: the leader's job resolves it on its next pass (never here).
    return IpGroupDomain(ip_group_id=ip_group_id, name=data.name, protocol=data.protocol,
                         port_start=data.port_start, port_end=data.port_end, label=data.label,
                         trust_public_private=data.trust_public_private)


def _check_domain_quota(db: Session, org_id: int, adding: int) -> None:
    from app.services.domain_service import MAX_DOMAINS_PER_ORG, org_domain_count
    if adding and org_domain_count(db, org_id) + adding > MAX_DOMAINS_PER_ORG:
        raise HTTPException(status_code=422,
                            detail=f"Hasta {MAX_DOMAINS_PER_ORG} dominios por organización")


def _entry_payload(data: IpGroupEntryCreate, ip_group_id: int) -> IpGroupEntry:
    return IpGroupEntry(
        ip_group_id=ip_group_id,
        ip_address=data.ip_address,
        protocol=data.protocol,
        port_start=data.port_start,
        port_end=data.port_end,
        label=data.label,
    )


@router.get("", response_model=list[IpGroupResponse])
def list_ip_groups(
    network_id: int | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    query = scoped(db.query(IpGroup), IpGroup, org)
    if network_id is not None:
        query = query.filter(IpGroup.network_id == network_id)
    return [_group_response(g) for g in query.all()]


@router.get("/{ip_group_id}", response_model=IpGroupResponse)
def get_ip_group(
    ip_group_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    g = get_scoped_or_404(db, IpGroup, ip_group_id, org, "IP Group not found")
    return _group_response(g)


@router.post("", response_model=IpGroupResponse, status_code=status.HTTP_201_CREATED)
def create_ip_group(
    body: IpGroupCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    network = get_scoped_or_404(db, Network, body.network_id, org, "Network not found")

    # Resource names stay unique across organizations (see docs/MULTITENANT.md).
    existing = db.query(IpGroup).filter(IpGroup.name == body.name).first()
    if existing:
        raise HTTPException(status_code=400, detail=f"IP Group '{body.name}' already exists")

    ip_group = IpGroup(
        name=body.name,
        network_id=body.network_id,
        description=body.description,
        org_id=network.org_id,
    )
    db.add(ip_group)
    db.flush()

    seen: set[tuple] = set()
    for entry_data in body.entries:
        key = (entry_data.ip_address, entry_data.protocol, entry_data.port_start, entry_data.port_end)
        if key in seen or _find_duplicate(db, ip_group.id, entry_data):
            raise HTTPException(status_code=400, detail=f"Destino repetido: {entry_data.ip_address}")
        seen.add(key)
        db.add(_entry_payload(entry_data, ip_group.id))
    _check_domain_quota(db, ip_group.org_id, len(body.domains))
    seen_domains: set[tuple] = set()
    for domain_data in body.domains:
        if _domain_key(domain_data) in seen_domains:
            raise HTTPException(status_code=400, detail=f"Destino repetido: {domain_data.name}")
        seen_domains.add(_domain_key(domain_data))
        _check_domain(db, ip_group.id, domain_data)
        db.add(_domain_payload(domain_data, ip_group.id))

    db.commit()
    db.refresh(ip_group)
    if body.domains:
        from app.services import domain_service
        domain_service.wake.set()
    _apply_instant(db)
    return _group_response(ip_group)


@router.patch("/{ip_group_id}", response_model=IpGroupResponse)
def update_ip_group(
    ip_group_id: int,
    body: IpGroupUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    g = get_scoped_or_404(db, IpGroup, ip_group_id, org, "IP Group not found")

    update_data = body.model_dump(exclude_unset=True)
    if update_data.get("network_id") is not None:
        net = db.get(Network, update_data["network_id"])
        if net is None or net.org_id != g.org_id:
            raise HTTPException(status_code=404, detail="Network not found")
    for key, value in update_data.items():
        setattr(g, key, value)

    db.commit()
    db.refresh(g)
    return _group_response(g)


@router.delete("/{ip_group_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_ip_group(
    ip_group_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    g = get_scoped_or_404(db, IpGroup, ip_group_id, org, "IP Group not found")

    from app.models.group import Policy
    policies_using = db.query(Policy).filter(Policy.dest_ip_group_id == ip_group_id).count()
    if policies_using > 0:
        raise HTTPException(status_code=400, detail=f"Cannot delete: {policies_using} policy(ies) reference this IP group")

    db.delete(g)
    db.commit()
    _apply_instant(db)


@router.post("/{ip_group_id}/entries", response_model=IpGroupEntryResponse, status_code=status.HTTP_201_CREATED)
def add_entry(
    ip_group_id: int,
    body: IpGroupEntryCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    g = get_scoped_or_404(db, IpGroup, ip_group_id, org, "IP Group not found")

    if _find_duplicate(db, ip_group_id, body):
        raise HTTPException(status_code=400, detail=f"{body.ip_address} ya está en este recurso")

    entry = _entry_payload(body, ip_group_id)
    db.add(entry)
    db.commit()
    db.refresh(entry)

    _apply_instant(db)
    return _entry_response(entry)


@router.patch("/{ip_group_id}/entries/{entry_id}", response_model=IpGroupEntryResponse)
def update_entry(
    ip_group_id: int,
    entry_id: int,
    body: IpGroupEntryUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    get_scoped_or_404(db, IpGroup, ip_group_id, org, "Entry not found")
    entry = db.query(IpGroupEntry).filter(
        IpGroupEntry.id == entry_id,
        IpGroupEntry.ip_group_id == ip_group_id,
    ).first()
    if not entry:
        raise HTTPException(status_code=404, detail="Entry not found")

    current = {
        "ip_address": entry.ip_address,
        "protocol": entry.protocol,
        "port_start": entry.port_start,
        "port_end": entry.port_end,
        "label": entry.label,
    }
    current.update(body.model_dump(exclude_unset=True))
    merged = IpGroupEntryCreate(**current)
    if _find_duplicate(db, ip_group_id, merged, exclude_id=entry.id):
        raise HTTPException(status_code=400, detail=f"{merged.ip_address} ya está en este recurso")

    for key, value in current.items():
        setattr(entry, key, value)

    db.commit()
    db.refresh(entry)
    _apply_instant(db)
    return _entry_response(entry)


@router.delete("/{ip_group_id}/entries/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_entry(
    ip_group_id: int,
    entry_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    get_scoped_or_404(db, IpGroup, ip_group_id, org, "Entry not found")
    entry = db.query(IpGroupEntry).filter(
        IpGroupEntry.id == entry_id,
        IpGroupEntry.ip_group_id == ip_group_id,
    ).first()
    if not entry:
        raise HTTPException(status_code=404, detail="Entry not found")

    db.delete(entry)
    db.commit()
    _apply_instant(db)


@router.post("/{ip_group_id}/domains", response_model=IpGroupDomainResponse, status_code=status.HTTP_201_CREATED)
def add_domain(
    ip_group_id: int,
    body: IpGroupDomainCreate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """A destination by name. Nothing opens until the leader's job resolves it (seconds)."""
    from app.services import domain_service

    g = get_scoped_or_404(db, IpGroup, ip_group_id, org, "IP Group not found")
    _check_domain(db, ip_group_id, body)
    _check_domain_quota(db, g.org_id, 1)
    domain = _domain_payload(body, ip_group_id)
    db.add(domain)
    db.commit()
    db.refresh(domain)
    domain_service.wake.set()
    audit_log(db, "ip_group.domain.create", user_id=admin.id, target_type="ip_group", target_id=ip_group_id,
              details={"name": domain.name, "port": domain.port_label, "label": domain.label,
                       "trust_public_private": domain.trust_public_private}, ip_address=_ip(request))
    return _domain_response(domain)


@router.patch("/{ip_group_id}/domains/{domain_id}", response_model=IpGroupDomainResponse)
def update_domain(
    ip_group_id: int,
    domain_id: int,
    body: IpGroupDomainUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Trust private answers from the public DNS (or not), or rename the destination. Changing the
    trust resolves it again on the next pass (never here)."""
    from app.services import domain_service

    get_scoped_or_404(db, IpGroup, ip_group_id, org, "Entry not found")
    domain = db.query(IpGroupDomain).filter(
        IpGroupDomain.id == domain_id, IpGroupDomain.ip_group_id == ip_group_id).first()
    if not domain:
        raise HTTPException(status_code=404, detail="Entry not found")
    changes = body.model_dump(exclude_unset=True)
    if changes.get("trust_public_private") is not None and changes["trust_public_private"] != domain.trust_public_private:
        domain.trust_public_private = changes["trust_public_private"]
        domain.seen_ips = "{}"  # what the old setting let in must not linger in the grace window
        domain.next_resolve_at = None
        domain_service.wake.set()
    if "label" in changes:
        domain.label = changes["label"]
    db.commit()
    db.refresh(domain)
    audit_log(db, "ip_group.domain.update", user_id=admin.id, target_type="ip_group", target_id=ip_group_id,
              details={"name": domain.name, **changes}, ip_address=_ip(request))
    return _domain_response(domain)


@router.delete("/{ip_group_id}/domains/{domain_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_domain(
    ip_group_id: int,
    domain_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    get_scoped_or_404(db, IpGroup, ip_group_id, org, "Entry not found")
    domain = db.query(IpGroupDomain).filter(
        IpGroupDomain.id == domain_id,
        IpGroupDomain.ip_group_id == ip_group_id,
    ).first()
    if not domain:
        raise HTTPException(status_code=404, detail="Entry not found")
    name = domain.name
    db.delete(domain)
    db.commit()
    audit_log(db, "ip_group.domain.delete", user_id=admin.id, target_type="ip_group", target_id=ip_group_id,
              details={"name": name}, ip_address=_ip(request))
    _apply_instant(db)


@router.post("/{ip_group_id}/resolve", status_code=status.HTTP_202_ACCEPTED)
def resolve_now(
    ip_group_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """"Resolver ahora": queues the resource's exact domains for the leader's job (never resolves
    in the request). Once every 30 s per resource."""
    from app.services import domain_service

    g = get_scoped_or_404(db, IpGroup, ip_group_id, org, "IP Group not found")
    try:
        queued = domain_service.request_resolution(db, g)
    except domain_service.TooSoon:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            detail="Ya se pidió hace un momento; esperá unos segundos") from None
    audit_log(db, "ip_group.resolve", user_id=admin.id, target_type="ip_group", target_id=ip_group_id,
              details={"queued": queued}, ip_address=_ip(request))
    return {"queued": queued}
