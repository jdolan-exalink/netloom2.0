"""Effective group membership, the same way the policy compiler sees it:
a device's own groups plus the groups of the user who owns it.

Multitenancy: a membership only counts when the group is in the peer's organization,
so a stray cross-organization row can never grant anything (docs/MULTITENANT.md).
"""
from sqlalchemy.orm import Session

from app.models.group import PeerGroup, PeerGroupMember
from app.models.organization import DEFAULT_ORG_ID
from app.models.peer import Peer
from app.models.user import User
from app.models.user_group import UserGroup


def ensure_all_group(db: Session, org_id: int = DEFAULT_ORG_ID) -> PeerGroup:
    """Return the organization's 'All' group, creating it when it has none yet."""
    group = db.query(PeerGroup).filter(PeerGroup.name == "All", PeerGroup.org_id == org_id).first()
    if group:
        return group
    group = PeerGroup(name="All", description="All peers — default access", org_id=org_id)
    db.add(group)
    db.flush()
    return group


def grant_default_all_group(db: Session, user_id: int, org_id: int | None = None) -> PeerGroup:
    """New people get their organization's 'All' group so their devices have a default grant."""
    if org_id is None:
        user = db.get(User, user_id)
        org_id = user.org_id if user is not None and user.org_id else DEFAULT_ORG_ID
    group = ensure_all_group(db, org_id)
    existing = db.query(UserGroup).filter(
        UserGroup.user_id == user_id,
        UserGroup.group_id == group.id,
    ).first()
    if not existing:
        db.add(UserGroup(user_id=user_id, group_id=group.id))
    return group


def effective_groups(db: Session) -> dict[int, set[int]]:
    """peer_id -> group ids (direct PeerGroupMember + owner's UserGroup), same organization only."""
    group_org = dict(db.query(PeerGroup.id, PeerGroup.org_id).all())
    peer_org: dict[int, int] = {}
    out: dict[int, set[int]] = {}
    by_user: dict[int, set[int]] = {}
    for ug in db.query(UserGroup).all():
        by_user.setdefault(ug.user_id, set()).add(ug.group_id)
    for peer_id, user_id, org_id in db.query(Peer.id, Peer.user_id, Peer.org_id).all():
        peer_org[peer_id] = org_id
        if user_id is not None and user_id in by_user:
            out.setdefault(peer_id, set()).update(by_user[user_id])
    for m in db.query(PeerGroupMember).all():
        out.setdefault(m.peer_id, set()).add(m.group_id)
    return {
        peer_id: {g for g in groups if group_org.get(g) == peer_org.get(peer_id)}
        for peer_id, groups in out.items()
    }
