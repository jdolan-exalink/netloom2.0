from sqlalchemy.orm import Session

from app.models.group import ADGroupMapping, PeerGroup
from app.models.organization import DEFAULT_ORG_ID

_UNSET = object()


def matching_mappings(db: Session, ad_groups: list[dict]) -> list[ADGroupMapping]:
    """Enabled mappings matched by the person's AD groups: by DN first, else by group name."""
    out: list[ADGroupMapping] = []
    for ad_group in ad_groups:
        mapping = (
            db.query(ADGroupMapping)
            .filter(ADGroupMapping.ad_group_dn == ad_group.get("dn"), ADGroupMapping.enabled == True)  # noqa: E712
            .order_by(ADGroupMapping.id)
            .first()
        )
        if mapping is None and ad_group.get("name"):
            mapping = (
                db.query(ADGroupMapping)
                .filter(ADGroupMapping.ad_group_name == ad_group["name"], ADGroupMapping.enabled == True)  # noqa: E712
                .order_by(ADGroupMapping.id)
                .first()
            )
        if mapping is not None and mapping not in out:
            out.append(mapping)
    return out


def org_for_mappings(mappings: list[ADGroupMapping]) -> int:
    """Organization a person provisioned from AD lands in (docs/MULTITENANT.md).

    Deterministic: among the matched mappings that name an organization, the one with the
    lowest id wins. No mapping names one: the Default organization (behavior before F14b).
    """
    with_org = sorted((m for m in mappings if m.org_id is not None), key=lambda m: m.id)
    return with_org[0].org_id if with_org else DEFAULT_ORG_ID


def groups_for_mappings(db: Session, mappings: list[ADGroupMapping], org_id: int | None = None) -> list[PeerGroup]:
    """NetLoom groups of the mappings; with org_id, only the ones of that organization."""
    groups: list[PeerGroup] = []
    for m in mappings:
        group = db.get(PeerGroup, m.netloom_group_id)
        if group is None or group in groups:
            continue
        if org_id is not None and group.org_id != org_id:
            continue  # a membership in another organization would never grant anything
        groups.append(group)
    return groups


def map_ad_groups_to_netloom(db: Session, ad_groups: list[dict]) -> list[PeerGroup]:
    """NetLoom groups a person gets from their AD groups (any organization)."""
    return groups_for_mappings(db, matching_mappings(db, ad_groups))


def validate_mapping_org(db: Session, netloom_group_id: int, org_id: int | None) -> None:
    """The organization must exist and the NetLoom group must belong to it (None: Default)."""
    from app.models.organization import Organization

    if org_id is not None and db.get(Organization, org_id) is None:
        raise ValueError("Organización no encontrada")
    group = db.get(PeerGroup, netloom_group_id)
    if group is None:
        raise LookupError("NetLoom group not found")
    if group.org_id != (org_id or DEFAULT_ORG_ID):
        raise ValueError("El grupo de NetLoom pertenece a otra organización: elegí esa organización en el mapeo")


def get_ad_group_mappings(db: Session) -> list[ADGroupMapping]:
    return db.query(ADGroupMapping).order_by(ADGroupMapping.priority.desc()).all()


def get_ad_group_mapping(db: Session, mapping_id: int) -> ADGroupMapping | None:
    return db.query(ADGroupMapping).filter(ADGroupMapping.id == mapping_id).first()


def create_ad_group_mapping(
    db: Session,
    ad_group_dn: str,
    ad_group_name: str,
    netloom_group_id: int,
    enabled: bool = True,
    priority: int = 0,
    org_id: int | None = None,
) -> ADGroupMapping:
    existing = (
        db.query(ADGroupMapping)
        .filter(ADGroupMapping.ad_group_dn == ad_group_dn)
        .first()
    )
    
    if existing:
        existing.netloom_group_id = netloom_group_id
        existing.ad_group_name = ad_group_name
        existing.enabled = enabled
        existing.priority = priority
        existing.org_id = org_id
        db.commit()
        db.refresh(existing)
        return existing
    
    mapping = ADGroupMapping(
        ad_group_dn=ad_group_dn,
        ad_group_name=ad_group_name,
        netloom_group_id=netloom_group_id,
        enabled=enabled,
        priority=priority,
        org_id=org_id,
    )
    db.add(mapping)
    db.commit()
    db.refresh(mapping)
    return mapping


def update_ad_group_mapping(
    db: Session,
    mapping_id: int,
    netloom_group_id: int | None = None,
    enabled: bool | None = None,
    priority: int | None = None,
    org_id=_UNSET,
) -> ADGroupMapping | None:
    mapping = get_ad_group_mapping(db, mapping_id)
    if not mapping:
        return None
    
    if netloom_group_id is not None:
        mapping.netloom_group_id = netloom_group_id
    if enabled is not None:
        mapping.enabled = enabled
    if priority is not None:
        mapping.priority = priority
    if org_id is not _UNSET:
        mapping.org_id = org_id
    
    db.commit()
    db.refresh(mapping)
    return mapping


def delete_ad_group_mapping(db: Session, mapping_id: int) -> bool:
    mapping = get_ad_group_mapping(db, mapping_id)
    if not mapping:
        return False
    
    db.delete(mapping)
    db.commit()
    return True


def bulk_create_ad_group_mappings(
    db: Session,
    mappings: list[dict],
) -> list[ADGroupMapping]:
    created = []
    for m in mappings:
        mapping = create_ad_group_mapping(
            db,
            ad_group_dn=m["ad_group_dn"],
            ad_group_name=m["ad_group_name"],
            netloom_group_id=m["netloom_group_id"],
            enabled=m.get("enabled", True),
            priority=m.get("priority", 0),
            org_id=m.get("org_id"),
        )
        created.append(mapping)
    return created
