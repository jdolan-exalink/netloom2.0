from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.group import PeerGroup, Policy
from app.schemas.policy import PolicyCreate, PolicyUpdate, PolicyMatrixResponse, PolicyMatrixRow, PolicyMatrixCell


def list_policies(
    db: Session,
    source_group_id: int | None = None,
    dest_group_id: int | None = None,
    scope=None,
) -> list[Policy]:
    from app.services.tenancy import scoped

    from sqlalchemy.orm import selectinload
    query = scoped(db.query(Policy), Policy, scope).options(selectinload(Policy.posture_checks))
    if source_group_id:
        query = query.filter(Policy.source_group_id == source_group_id)
    if dest_group_id:
        query = query.filter(Policy.dest_group_id == dest_group_id)
    return query.order_by(Policy.position, Policy.id).all()


def policy_org(db: Session, source_group_id, dest_group_id, dest_ip_group_id, scope=None) -> int:
    """A policy lives in its source group's organization; every referenced object must be there too."""
    from fastapi import HTTPException

    from app.models.ip_group import IpGroup

    source = db.get(PeerGroup, source_group_id) if source_group_id is not None else None
    if source is None or (scope is not None and not scope.sees(source.org_id)):
        raise HTTPException(status_code=404, detail="Group not found")
    if dest_group_id is not None:
        dest = db.get(PeerGroup, dest_group_id)
        if dest is None or dest.org_id != source.org_id:
            raise HTTPException(status_code=404, detail="Group not found")
    if dest_ip_group_id is not None:
        resource = db.get(IpGroup, dest_ip_group_id)
        if resource is None or resource.org_id != source.org_id:
            raise HTTPException(status_code=404, detail="IP Group not found")
    return source.org_id


def _checks(db: Session, ids, org_id: int, action: str):
    """Posture checks for a rule: 422 when unknown, of another organization, or on a deny."""
    from fastapi import HTTPException

    from app.services.posture_check_service import PostureCheckError, resolve
    try:
        return resolve(db, ids, org_id, action)
    except PostureCheckError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


def create_policy(db: Session, data: PolicyCreate, scope=None) -> Policy:
    org_id = policy_org(db, data.source_group_id, data.dest_group_id, data.dest_ip_group_id, scope)
    checks = _checks(db, data.posture_check_ids, org_id, data.action) if data.posture_check_ids is not None else None
    # Check for existing policy with same source/dest/direction
    existing = db.query(Policy).filter(
        Policy.source_group_id == data.source_group_id,
        Policy.dest_group_id == data.dest_group_id,
        Policy.dest_ip_group_id == data.dest_ip_group_id,
        Policy.direction == data.direction,
    ).first()
    
    if existing:
        existing.action = data.action
        existing.enabled = data.enabled
        if checks is not None:
            existing.posture_checks = checks
        elif data.action != "allow":
            existing.posture_checks = []  # an allow that becomes a deny lets go of its checks
        db.commit()
        db.refresh(existing)
        return existing
    
    max_pos = db.query(func.max(Policy.position)).scalar() or 0
    policy = Policy(
        source_group_id=data.source_group_id,
        dest_group_id=data.dest_group_id,
        dest_ip_group_id=data.dest_ip_group_id,
        direction=data.direction,
        action=data.action,
        enabled=data.enabled,
        position=max_pos + 1,
        org_id=org_id,
        posture_checks=checks or [],
    )
    db.add(policy)
    db.commit()
    db.refresh(policy)
    return policy


def update_policy(db: Session, policy: Policy, data: PolicyUpdate) -> Policy:
    updates = data.model_dump(exclude_none=True)
    action = updates.get("action", policy.action)
    check_ids = updates.pop("posture_check_ids", None)
    if check_ids is not None:
        policy.posture_checks = _checks(db, check_ids, policy.org_id, action)
    elif action != "allow":
        policy.posture_checks = []  # an allow that becomes a deny lets go of its checks
    policy_org(db, updates.get("source_group_id", policy.source_group_id),
               updates.get("dest_group_id", policy.dest_group_id),
               updates.get("dest_ip_group_id", policy.dest_ip_group_id))
    if db.get(PeerGroup, updates.get("source_group_id", policy.source_group_id)).org_id != policy.org_id:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Group not found")
    for key, value in updates.items():
        setattr(policy, key, value)
    db.commit()
    db.refresh(policy)
    return policy


def delete_policy(db: Session, policy_id: int, scope=None) -> bool:
    from app.services.tenancy import scoped

    policy = scoped(db.query(Policy), Policy, scope).filter(Policy.id == policy_id).first()
    if not policy:
        return False
    db.delete(policy)
    db.commit()
    return True


def get_policy_matrix(db: Session, scope=None) -> PolicyMatrixResponse:
    from app.services.tenancy import scoped

    source_groups = scoped(db.query(PeerGroup), PeerGroup, scope).order_by(PeerGroup.name).all()
    dest_groups = list(source_groups)
    policies = scoped(db.query(Policy), Policy, scope).all()

    # Build lookup: (source_group_id, dest_group_id, direction) -> policy
    policy_map: dict[tuple[int, int, str], Policy] = {
        (p.source_group_id, p.dest_group_id, p.direction): p for p in policies
    }

    dest_group_ids = [g.id for g in dest_groups]
    dest_group_names = {g.id: g.name for g in dest_groups}

    rows: list[PolicyMatrixRow] = []
    for source_group in source_groups:
        dest_cells: dict[int, PolicyMatrixCell] = {}
        for dest_group in dest_groups:
            # Check for policies in both directions
            outbound_pol = policy_map.get((source_group.id, dest_group.id, "outbound"))
            inbound_pol = policy_map.get((source_group.id, dest_group.id, "inbound"))
            both_pol = policy_map.get((source_group.id, dest_group.id, "both"))
            
            # Prefer 'both' if exists, otherwise use outbound
            pol = both_pol or outbound_pol
            
            dest_cells[dest_group.id] = PolicyMatrixCell(
                action=pol.action if pol else None,
                policy_id=pol.id if pol else None,
                direction=pol.direction if pol else None,
            )
        
        rows.append(PolicyMatrixRow(
            source_group_id=source_group.id,
            source_group_name=source_group.name,
            dest_groups=dest_cells,
        ))

    return PolicyMatrixResponse(
        source_groups=rows,
        dest_group_ids=dest_group_ids,
        dest_group_names=dest_group_names,
    )
