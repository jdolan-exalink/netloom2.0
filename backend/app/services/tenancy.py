"""Organization (tenant) scoping. See docs/MULTITENANT.md.

* Every tenant-scoped row has ``org_id`` (organizations.id; 1 is the Default organization).
* A superadmin sees every organization; ``X-Netloom-Org: <id>`` narrows the view to one
  (and new rows go there). Without the header lists span all organizations and creates go
  to the Default organization unless the request names one.
* Everyone else is pinned to their own organization: the header is ignored.
* Objects of another organization are reported as missing (404), never as forbidden.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from fastapi import HTTPException, status
from sqlalchemy.orm import Query, Session

from app.models.organization import DEFAULT_ORG_ID, Organization
from app.models.user import User

ORG_HEADER = "X-Netloom-Org"


@dataclass
class OrgScope:
    user: User
    org_id: int | None  # None: a superadmin looking at every organization

    @property
    def is_superadmin(self) -> bool:
        return bool(self.user.is_superadmin)

    @property
    def all_orgs(self) -> bool:
        return self.org_id is None

    def sees(self, org_id: int | None) -> bool:
        return self.org_id is None or org_id == self.org_id

    def target(self, requested: int | None = None) -> int:
        """Organization a new row goes to: the active one, else what the request names, else Default."""
        if self.org_id is not None:
            return self.org_id
        return requested or DEFAULT_ORG_ID


def resolve_scope(db: Session, user: User, header: str | None) -> OrgScope:
    if not user.is_superadmin:
        return OrgScope(user=user, org_id=user.org_id or DEFAULT_ORG_ID)
    value = (header or "").strip().lower()
    if value in ("", "all", "*"):
        return OrgScope(user=user, org_id=None)
    try:
        org_id = int(value)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid {ORG_HEADER} header")
    if db.get(Organization, org_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
    return OrgScope(user=user, org_id=org_id)


# ── Query helpers ────────────────────────────────────────────────────────────

def scoped(query: Query, model, scope: OrgScope | None) -> Query:
    """Filter a query to the scope's organization (no-op for a superadmin seeing all)."""
    if scope is None or scope.org_id is None:
        return query
    return query.filter(model.org_id == scope.org_id)


def get_scoped(db: Session, model, obj_id: int | None, scope: OrgScope | None):
    if obj_id is None:
        return None
    obj = db.get(model, obj_id)
    if obj is None or (scope is not None and not scope.sees(obj.org_id)):
        return None
    return obj


def get_scoped_or_404(db: Session, model, obj_id: int | None, scope: OrgScope | None, detail: str = "Not found"):
    obj = get_scoped(db, model, obj_id, scope)
    if obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)
    return obj


def require_org_refs(db: Session, model, ids: Iterable[int] | None, org_id: int, detail: str = "Not found") -> None:
    """Every id must exist and belong to ``org_id`` (foreign references in a request body)."""
    wanted = {i for i in (ids or []) if i is not None}
    if not wanted:
        return
    found = {row[0] for row in db.query(model.id).filter(model.id.in_(wanted), model.org_id == org_id).all()}
    if found != wanted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)


def org_names(db: Session) -> dict[int, str]:
    return {o.id: o.name for o in db.query(Organization).all()}


def org_count(db: Session) -> int:
    return db.query(Organization).count()


# ── Safety net: new child rows inherit their parent's organization ───────────

def _inherit_org(session, flush_context, instances) -> None:  # noqa: ARG001
    """Rows created without an explicit org_id take it from the row they hang off.

    Routers set org_id explicitly; this covers service code paths (agents, enrollment,
    auto-created networks/policies) so a child can never land in the Default organization
    while its parent lives in another one.
    """
    from app.models.api_token import ApiToken
    from app.models.connection_log import ConnectionLog
    from app.models.device import Device
    from app.models.group import PeerGroup, Policy
    from app.models.ip_group import IpGroup
    from app.models.network import Network
    from app.models.peer import Peer
    from app.models.router_target import RouterTarget

    def org_of(model, obj_id):
        if obj_id is None:
            return None
        parent = session.get(model, obj_id)
        return getattr(parent, "org_id", None) if parent is not None else None

    parents = {
        Device: (User, "user_id"),
        ApiToken: (User, "user_id"),
        RouterTarget: (Peer, "peer_id"),
        Policy: (PeerGroup, "source_group_id"),
        IpGroup: (Network, "network_id"),
        Network: (Peer, "peer_id"),
        Peer: (User, "user_id"),
        ConnectionLog: (Peer, "peer_id"),
    }
    for obj in list(session.new):
        spec = parents.get(type(obj))
        if spec is None or getattr(obj, "org_id", None) is not None:
            continue
        model, attr = spec
        org_id = org_of(model, getattr(obj, attr, None))
        if org_id is not None:
            obj.org_id = org_id


def install_session_hooks() -> None:
    from sqlalchemy import event
    from sqlalchemy.orm import Session as _Session

    if not event.contains(_Session, "before_flush", _inherit_org):
        event.listen(_Session, "before_flush", _inherit_org)


install_session_hooks()
