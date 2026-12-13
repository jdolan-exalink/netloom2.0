from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import current_org, require_admin
from app.services.tenancy import OrgScope, get_scoped_or_404, scoped
from app.models.ip_group import IpGroup, IpGroupEntry
from app.models.network import Network
from app.models.user import User
from app.schemas.ip_group import (
    IpGroupCreate,
    IpGroupEntryCreate,
    IpGroupEntryResponse,
    IpGroupEntryUpdate,
    IpGroupResponse,
    IpGroupUpdate,
)

router = APIRouter(prefix="/api/ip-groups", tags=["ip-groups"])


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

    db.commit()
    db.refresh(ip_group)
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
