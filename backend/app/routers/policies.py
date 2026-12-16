from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import current_org, require_admin
from app.services.tenancy import OrgScope, get_scoped_or_404, scoped
from app.models.group import Policy
from app.models.user import User
from app.schemas.policy import PolicyCreate, PolicyUpdate, PolicyMatrixResponse, PolicyResponse
from app.services import policy_service, wg_service
from app.services import iptables_service
from app.services.audit_service import diff as audit_diff, log as audit_log, snapshot as audit_snapshot

POLICY_AUDIT_FIELDS = ("source_group_id", "dest_group_id", "dest_ip_group_id", "direction", "action", "enabled",
                       "posture_check_ids")


def _apply_instant(db: Session) -> None:
    from app.services.sync_service import apply_permission_changes
    apply_permission_changes(db)

router = APIRouter(prefix="/api/policies", tags=["policies"])


@router.get("/preview")
def preview_permissions(db: Session = Depends(get_db), _: User = Depends(require_admin),
                        org: OrgScope = Depends(current_org)):
    from app.models.peer import Peer
    from app.services.policy_compiler import compile_access
    rows = []
    for p in scoped(db.query(Peer), Peer, org).filter(Peer.is_enabled == True, Peer.peer_type != "server").all():
        access = compile_access(db, p.id, force_policies=True)
        rows.append({
            "peer_id": p.id,
            "name": p.name,
            "source": p.assigned_ip,
            "allowed_cidrs": sorted(access.full),
            "port_rules": access.port_labels,
        })
    return rows


@router.get("/firewall-rules")
def get_firewall_rules(
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Return live iptables NETLOOM-FWD rules for the UI."""
    return iptables_service.get_fwd_rules()


@router.get("", response_model=list[PolicyResponse])
def list_policies(
    source_group_id: int | None = None,
    dest_group_id: int | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    return policy_service.list_policies(db, source_group_id=source_group_id, dest_group_id=dest_group_id, scope=org)


@router.get("/matrix", response_model=PolicyMatrixResponse)
def get_policy_matrix(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    return policy_service.get_policy_matrix(db, org)


@router.post("", response_model=PolicyResponse, status_code=status.HTTP_201_CREATED)
def create_policy(
    body: PolicyCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    policy = policy_service.create_policy(db, body, org)
    audit_log(db, "policy.create", user_id=user.id, target_type="policy", target_id=policy.id,
              changes=audit_diff({}, audit_snapshot(policy, POLICY_AUDIT_FIELDS)))
    _apply_instant(db)
    return policy


@router.patch("/reorder", status_code=status.HTTP_200_OK)
def reorder_policies(
    ids: list[int],
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Update policy positions from an ordered list of IDs (index = position)."""
    for idx, policy_id in enumerate(ids):
        scoped(db.query(Policy), Policy, org).filter(Policy.id == policy_id).update({"position": idx})
    db.commit()
    _apply_instant(db)
    return {"ok": True}


@router.patch("/{policy_id}", response_model=PolicyResponse)
def update_policy(
    policy_id: int,
    body: PolicyUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    policy = get_scoped_or_404(db, Policy, policy_id, org, "Policy not found")
    before = audit_snapshot(policy, POLICY_AUDIT_FIELDS)
    policy = policy_service.update_policy(db, policy, body)
    changes = audit_diff(before, audit_snapshot(policy, POLICY_AUDIT_FIELDS))
    if changes:
        audit_log(db, "policy.update", user_id=user.id, target_type="policy", target_id=policy.id, changes=changes)
    _apply_instant(db)
    return policy


@router.delete("/{policy_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_policy(
    policy_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    existing = scoped(db.query(Policy), Policy, org).filter(Policy.id == policy_id).first()
    before = audit_snapshot(existing, POLICY_AUDIT_FIELDS) if existing else {}
    policy_org_id = existing.org_id if existing else None
    deleted = policy_service.delete_policy(db, policy_id, org)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Policy not found")
    audit_log(db, "policy.delete", user_id=user.id, target_type="policy", target_id=policy_id,
              changes={f: {"old": v, "new": None} for f, v in before.items() if v is not None},
              org_id=policy_org_id)
    _apply_instant(db)
