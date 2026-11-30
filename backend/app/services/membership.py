"""Effective group membership, the same way the policy compiler sees it:
a device's own groups plus the groups of the user who owns it."""
from sqlalchemy.orm import Session

from app.models.group import PeerGroupMember
from app.models.peer import Peer
from app.models.user_group import UserGroup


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
