"""Effective group membership, the same way the policy compiler sees it:
a device's own groups plus the groups of the user who owns it."""
from sqlalchemy.orm import Session

from app.models.group import PeerGroup, PeerGroupMember
from app.models.peer import Peer
from app.models.user_group import UserGroup


def ensure_all_group(db: Session) -> PeerGroup:
    """Return the 'All' group, creating it when the database has none yet."""
    group = db.query(PeerGroup).filter(PeerGroup.name == "All").first()
    if group:
        return group
    group = PeerGroup(name="All", description="All peers — default access")
    db.add(group)
    db.flush()
    return group


def grant_default_all_group(db: Session, user_id: int) -> PeerGroup:
    """New people get the 'All' group so their devices have a default grant."""
    group = ensure_all_group(db)
    existing = db.query(UserGroup).filter(
        UserGroup.user_id == user_id,
        UserGroup.group_id == group.id,
    ).first()
    if not existing:
        db.add(UserGroup(user_id=user_id, group_id=group.id))
    return group


def effective_groups(db: Session) -> dict[int, set[int]]:
    """peer_id -> group ids (direct PeerGroupMember + owner's UserGroup)."""
    out: dict[int, set[int]] = {}
    for m in db.query(PeerGroupMember).all():
        out.setdefault(m.peer_id, set()).add(m.group_id)
    by_user: dict[int, set[int]] = {}
    for ug in db.query(UserGroup).all():
        by_user.setdefault(ug.user_id, set()).add(ug.group_id)
    for peer_id, user_id in db.query(Peer.id, Peer.user_id).filter(Peer.user_id.isnot(None)).all():
        if user_id in by_user:
            out.setdefault(peer_id, set()).update(by_user[user_id])
    return out
