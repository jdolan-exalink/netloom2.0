"""SCIM 2.0 provisioning logic, without HTTP (docs/superpowers/specs/2026-12-15-scim-design.md).

Identity providers (Entra ID, Okta, JumpCloud, OneLogin, Authentik) push people and groups.
Rules: never touch local or AD accounts or superadmins; a token only reaches its organization;
`active=false` and DELETE disable the person and their devices; only what SCIM disabled is
re-enabled; a person's NetLoom groups are the ones linked to their SCIM groups.
"""
import hashlib
import logging
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.group import PeerGroup
from app.models.scim import ScimGroup, ScimGroupMember, ScimToken
from app.models.user import User
from app.models.user_group import UserGroup

logger = logging.getLogger(__name__)
TOKEN_PREFIX = "nls_"
PREFIX_LEN = len(TOKEN_PREFIX) + 8
LAST_USED_RESOLUTION = timedelta(minutes=1)
SOURCE = "scim"


class ScimError(Exception):
    def __init__(self, status: int, detail: str, scim_type: str | None = None):
        super().__init__(detail)
        self.status, self.detail, self.scim_type = status, detail, scim_type


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


# ── Tokens ───────────────────────────────────────────────────────────────────

def create_token(db: Session, org_id: int, name: str) -> tuple[ScimToken, str]:
    raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
    t = ScimToken(org_id=org_id, name=name, prefix=raw[:PREFIX_LEN], token_hash=_hash(raw))
    db.add(t)
    db.commit()
    return t, raw


def revoke_token(db: Session, token: ScimToken) -> None:
    token.revoked_at = token.revoked_at or _now()
    db.commit()


def authenticate(db: Session, authorization: str | None) -> ScimToken | None:
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    raw = authorization[7:].strip()
    if not raw.startswith(TOKEN_PREFIX):
        return None
    t = db.query(ScimToken).filter(ScimToken.token_hash == _hash(raw)).first()
    if t is None or t.revoked_at is not None:
        return None
    now = _now()
    if t.last_used_at is None or now - t.last_used_at >= LAST_USED_RESOLUTION:
        t.last_used_at = now
        db.commit()
    return t


# ── Helpers ──────────────────────────────────────────────────────────────────

def as_bool(value) -> bool:
    """Entra sends "True"/"False" as text."""
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes")
    return bool(value)


def _primary_email(body: dict) -> str | None:
    emails = body.get("emails") or []
    if isinstance(emails, list) and emails:
        chosen = next((e for e in emails if isinstance(e, dict) and as_bool(e.get("primary"))), emails[0])
        if isinstance(chosen, dict) and chosen.get("value"):
            return str(chosen["value"]).strip().lower()
    name = str(body.get("userName") or "")
    return name.strip().lower() if "@" in name else None


def _touchable(u: User) -> bool:
    return u.auth_source == SOURCE and not u.is_superadmin and u.username != "admin"


def _audit(db: Session, action: str, user: User | None = None, org_id: int | None = None,
           actor: int | None = None, **details) -> None:
    from app.services.audit_service import log as audit_log
    audit_log(db, action, user_id=actor, target_type="user" if user else None, target_id=user.id if user else None,
              details={"source": SOURCE, **({"username": user.username} if user else {}), **details},
              org_id=org_id if org_id is not None else (user.org_id if user else None))


def _apply(db: Session) -> None:
    from app.services import sync_service
    try:
        sync_service.apply_permission_changes(db)
    except Exception:  # noqa: BLE001 — saved; the next apply retries
        logger.exception("SCIM: could not apply permissions")


def _set_active(db: Session, u: User, active: bool) -> bool:
    """Disable (sessions, devices) or re-enable what SCIM disabled. True if it changed."""
    from app.routers.users import _set_owned_peers_enabled
    from app.services.auth_service import revoke_all_user_tokens

    if not _touchable(u):
        return False
    if not active and u.is_active:
        u.is_active, u.disabled_by_sync = False, True
        db.commit()
        revoke_all_user_tokens(db, u.id)
        _set_owned_peers_enabled(db, u.id, False)
        db.commit()
        _audit(db, "scim.user.disable", u)
        return True
    if active and not u.is_active and u.disabled_by_sync:
        u.is_active, u.disabled_by_sync = True, False
        _set_owned_peers_enabled(db, u.id, True)
        db.commit()
        _audit(db, "scim.user.enable", u)
        return True
    return False


# ── Users ────────────────────────────────────────────────────────────────────

USER_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:User"
GROUP_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:Group"
LIST_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:ListResponse"


def user_resource(u: User) -> dict:
    out = {"schemas": [USER_SCHEMA], "id": u.scim_id, "userName": u.username, "active": bool(u.is_active),
           "meta": {"resourceType": "User", "location": f"/api/scim/v2/Users/{u.scim_id}"}}
    if u.scim_external_id:
        out["externalId"] = u.scim_external_id
    if u.email:
        out["emails"] = [{"value": u.email, "type": "work", "primary": True}]
    return out


def get_user(db: Session, org_id: int, scim_id: str) -> User:
    u = db.query(User).filter(User.scim_id == scim_id, User.org_id == org_id).first()
    if u is None:
        raise ScimError(404, "Resource not found")
    return u


FILTER = re.compile(r'^\s*(\w+)\s+eq\s+"([^"]*)"\s*$', re.IGNORECASE)


def _parse_filter(flt: str | None, allowed: dict[str, str]) -> tuple[str, str] | None:
    if not flt:
        return None
    m = FILTER.match(flt)
    if not m or m.group(1).lower() not in allowed:
        raise ScimError(400, f"Unsupported filter: {flt}", "invalidFilter")
    return allowed[m.group(1).lower()], m.group(2)


def page(items: list, start: int, count: int | None) -> dict:
    start = max(1, start or 1)
    chunk = items[start - 1:] if count is None else items[start - 1:start - 1 + max(0, count)]
    return {"schemas": [LIST_SCHEMA], "totalResults": len(items), "startIndex": start, "itemsPerPage": len(chunk),
            "Resources": chunk}


def list_users(db: Session, org_id: int, flt: str | None, start: int, count: int | None) -> dict:
    q = db.query(User).filter(User.org_id == org_id, User.scim_id.isnot(None))
    f = _parse_filter(flt, {"username": "userName", "externalid": "externalId"})
    if f and f[0] == "userName":
        q = q.filter(func.lower(User.username) == f[1].strip().lower())
    elif f:
        q = q.filter(User.scim_external_id == f[1])
    return page([user_resource(u) for u in q.order_by(User.id).all()], start, count)


def _check_domain(db: Session, org_id: int, value: str | None) -> None:
    """An email (or email-like userName) of a domain another organization owns is theirs: SSO
    matches people by email, so letting a tenant's IdP create it would squat their person."""
    from app.services.identity import org_for_email

    owner = org_for_email(db, value.strip().lower() if value else None)
    if owner is not None and owner != org_id:
        raise ScimError(409, "That email domain belongs to another organization", "uniqueness")


def _check_email(db: Session, email: str | None, me: int | None, org_id: int | None = None) -> None:
    if org_id is not None:
        _check_domain(db, org_id, email)
    if email and db.query(User).filter(func.lower(User.email) == email, User.id != (me or 0)).first():
        raise ScimError(409, "Another account already uses that email", "uniqueness")


def create_user(db: Session, org_id: int, body: dict) -> User:
    from app.services.auth_service import NO_LOCAL_PASSWORD

    name = str(body.get("userName") or "").strip().lower()
    if not name:
        raise ScimError(400, "userName is required", "invalidValue")
    email = _primary_email(body)
    _check_domain(db, org_id, name)
    _check_domain(db, org_id, email)
    existing = db.query(User).filter(func.lower(User.username) == name).first()
    if existing is not None:
        # Re-link only a person SCIM itself provisioned and deleted, in this organization.
        if not (_touchable(existing) and existing.org_id == org_id and existing.scim_id is None):
            raise ScimError(409, "userName already exists", "uniqueness")
        _check_email(db, email, existing.id)
        existing.scim_id, existing.scim_external_id = str(uuid.uuid4()), body.get("externalId")
        existing.email = email or existing.email
        db.commit()
        _set_active(db, existing, as_bool(body.get("active", True)))
        _audit(db, "scim.user.create", existing, relinked=True)
        return existing
    _check_email(db, email, None)
    u = User(username=name, email=email, password_hash=NO_LOCAL_PASSWORD, auth_source=SOURCE, org_id=org_id,
             is_active=as_bool(body.get("active", True)), is_admin=False, must_change_password=False,
             scim_id=str(uuid.uuid4()), scim_external_id=body.get("externalId"))
    if not u.is_active:
        u.disabled_by_sync = True
    db.add(u)
    db.commit()
    _audit(db, "scim.user.create", u)
    return u


def _set_attr(db: Session, u: User, attr: str, value) -> None:
    attr = attr.lower()
    if attr == "active":
        _set_active(db, u, as_bool(value))
    elif attr == "username" and value:
        name = str(value).strip().lower()
        _check_domain(db, u.org_id, name)
        if name != u.username:
            if db.query(User).filter(func.lower(User.username) == name, User.id != u.id).first():
                raise ScimError(409, "userName already exists", "uniqueness")
            u.username = name
    elif attr == "externalid":
        u.scim_external_id = value
    elif attr.startswith("emails"):
        email = _primary_email({"emails": value if isinstance(value, list) else [{"value": value, "primary": True}]})
        _check_email(db, email, u.id, u.org_id)
        u.email = email
    # other attributes (name, displayName, title…) are accepted and ignored


def replace_user(db: Session, org_id: int, scim_id: str, body: dict) -> User:
    u = get_user(db, org_id, scim_id)
    if _touchable(u):
        for attr in ("userName", "externalId"):
            if attr in body:
                _set_attr(db, u, attr, body[attr])
        if "emails" in body:
            _set_attr(db, u, "emails", body["emails"])
        db.commit()
        _set_active(db, u, as_bool(body.get("active", True)))
    return u


def patch_user(db: Session, org_id: int, scim_id: str, body: dict) -> User:
    u = get_user(db, org_id, scim_id)
    if not _touchable(u):
        return u
    for op in body.get("Operations") or []:
        kind = str(op.get("op", "")).lower()
        if kind not in ("add", "replace", "remove"):
            raise ScimError(400, f"Unsupported op {op.get('op')}", "invalidSyntax")
        path, value = op.get("path"), op.get("value")
        if kind == "remove":
            if path and path.lower() == "externalid":
                u.scim_external_id = None
            continue
        if path:
            _set_attr(db, u, path.split("[")[0] if not path.lower().startswith("emails") else path, value)
        elif isinstance(value, dict):
            for k, v in value.items():
                _set_attr(db, u, k.split("[")[0] if not k.lower().startswith("emails") else k, v)
    db.commit()
    return u


def delete_user(db: Session, org_id: int, scim_id: str) -> None:
    u = get_user(db, org_id, scim_id)
    if not _touchable(u):
        raise ScimError(404, "Resource not found")
    _set_active(db, u, False)
    db.query(ScimGroupMember).filter(ScimGroupMember.user_id == u.id).delete()
    u.scim_id = None
    db.commit()
    _audit(db, "scim.user.delete", u)
    refresh_groups(db, [u.id])


# ── NetLoom groups of SCIM people ────────────────────────────────────────────

def refresh_groups(db: Session, user_ids: list[int]) -> None:
    """A SCIM person's NetLoom groups = the ones linked to their SCIM groups."""
    from app.services.sync_service import clear_default_user_peer_groups

    changed = False
    for uid in set(user_ids):
        u = db.get(User, uid)
        if u is None or not _touchable(u):
            continue
        wanted = {gid for (gid,) in db.query(ScimGroup.peer_group_id)
                  .join(ScimGroupMember, ScimGroupMember.scim_group_id == ScimGroup.id)
                  .filter(ScimGroupMember.user_id == uid, ScimGroup.peer_group_id.isnot(None),
                          ScimGroup.org_id == u.org_id)}
        current = {ug.group_id for ug in db.query(UserGroup).filter(UserGroup.user_id == uid)}
        if wanted == current:
            continue
        clear_default_user_peer_groups(db, uid)
        db.query(UserGroup).filter(UserGroup.user_id == uid).delete()
        for gid in wanted:
            db.add(UserGroup(user_id=uid, group_id=gid))
        changed = True
    db.commit()
    if changed:
        _apply(db)


# ── Groups ───────────────────────────────────────────────────────────────────

def group_resource(db: Session, g: ScimGroup) -> dict:
    members = (db.query(User).join(ScimGroupMember, ScimGroupMember.user_id == User.id)
               .filter(ScimGroupMember.scim_group_id == g.id).order_by(User.id).all())
    out = {"schemas": [GROUP_SCHEMA], "id": g.id, "displayName": g.display_name,
           "members": [{"value": u.scim_id, "display": u.username} for u in members if u.scim_id],
           "meta": {"resourceType": "Group", "location": f"/api/scim/v2/Groups/{g.id}"}}
    if g.external_id:
        out["externalId"] = g.external_id
    return out


def get_group(db: Session, org_id: int, gid: str) -> ScimGroup:
    g = db.query(ScimGroup).filter(ScimGroup.id == gid, ScimGroup.org_id == org_id).first()
    if g is None:
        raise ScimError(404, "Resource not found")
    return g


def list_groups(db: Session, org_id: int, flt: str | None, start: int, count: int | None) -> dict:
    q = db.query(ScimGroup).filter(ScimGroup.org_id == org_id)
    f = _parse_filter(flt, {"displayname": "displayName", "externalid": "externalId"})
    if f and f[0] == "displayName":
        q = q.filter(func.lower(ScimGroup.display_name) == f[1].strip().lower())
    elif f:
        q = q.filter(ScimGroup.external_id == f[1])
    return page([group_resource(db, g) for g in q.order_by(ScimGroup.created_at, ScimGroup.id).all()], start, count)


def _member_ids(db: Session, org_id: int, values) -> set[int]:
    """User ids of the SCIM ids given, in this organization; unknown ones are ignored."""
    ids = [str(v.get("value")) for v in (values or []) if isinstance(v, dict) and v.get("value")]
    if not ids:
        return set()
    return {uid for (uid,) in db.query(User.id).filter(User.scim_id.in_(ids), User.org_id == org_id)}


def _members(db: Session, g: ScimGroup) -> set[int]:
    return {uid for (uid,) in db.query(ScimGroupMember.user_id).filter(ScimGroupMember.scim_group_id == g.id)}


def _set_members(db: Session, g: ScimGroup, wanted: set[int]) -> set[int]:
    """Make the group's members `wanted`; returns every user whose membership changed."""
    current = _members(db, g)
    for uid in current - wanted:
        db.query(ScimGroupMember).filter_by(scim_group_id=g.id, user_id=uid).delete()
    for uid in wanted - current:
        db.add(ScimGroupMember(scim_group_id=g.id, user_id=uid))
    db.commit()
    return current ^ wanted


def _namesake(db: Session, org_id: int, name: str) -> int | None:
    g = db.query(PeerGroup).filter(PeerGroup.org_id == org_id, func.lower(PeerGroup.name) == name.strip().lower()).first()
    return g.id if g else None


def create_group(db: Session, org_id: int, body: dict) -> ScimGroup:
    name = str(body.get("displayName") or "").strip()
    if not name:
        raise ScimError(400, "displayName is required", "invalidValue")
    if db.query(ScimGroup).filter(ScimGroup.org_id == org_id, func.lower(ScimGroup.display_name) == name.lower()).first():
        raise ScimError(409, "displayName already exists", "uniqueness")
    g = ScimGroup(id=str(uuid.uuid4()), org_id=org_id, display_name=name, external_id=body.get("externalId"),
                  peer_group_id=_namesake(db, org_id, name))
    db.add(g)
    db.commit()
    changed = _set_members(db, g, _member_ids(db, org_id, body.get("members")))
    _audit(db, "scim.group.create", org_id=org_id, group=name, linked=g.peer_group_id)
    refresh_groups(db, list(changed))
    return g


def replace_group(db: Session, org_id: int, gid: str, body: dict) -> ScimGroup:
    g = get_group(db, org_id, gid)
    if body.get("displayName"):
        g.display_name = str(body["displayName"]).strip()
    if "externalId" in body:
        g.external_id = body.get("externalId")
    db.commit()
    refresh_groups(db, list(_set_members(db, g, _member_ids(db, org_id, body.get("members")))))
    return g


MEMBER_PATH = re.compile(r'^members\[\s*value\s+eq\s+"([^"]+)"\s*\]$', re.IGNORECASE)


def patch_group(db: Session, org_id: int, gid: str, body: dict) -> ScimGroup:
    g = get_group(db, org_id, gid)
    wanted = _members(db, g)
    for op in body.get("Operations") or []:
        kind = str(op.get("op", "")).lower()
        path, value = (op.get("path") or "").strip(), op.get("value")
        if kind not in ("add", "replace", "remove"):
            raise ScimError(400, f"Unsupported op {op.get('op')}", "invalidSyntax")
        m = MEMBER_PATH.match(path)
        if m:  # remove members[value eq "id"]
            wanted -= _member_ids(db, org_id, [{"value": m.group(1)}])
        elif path.lower() == "members":
            ids = _member_ids(db, org_id, value if isinstance(value, list) else [value])
            if kind == "add":
                wanted |= ids
            elif kind == "replace":
                wanted = ids
            else:
                wanted = set() if not value else wanted - ids
        elif path.lower() == "displayname" or (not path and isinstance(value, dict)):
            name = value if path else value.get("displayName")
            if name:
                g.display_name = str(name).strip()
            if not path and isinstance(value, dict) and "members" in value:
                wanted = _member_ids(db, org_id, value["members"])
        elif path.lower() == "externalid":
            g.external_id = None if kind == "remove" else value
    db.commit()
    refresh_groups(db, list(_set_members(db, g, wanted)))
    return g


def delete_group(db: Session, org_id: int, gid: str) -> None:
    g = get_group(db, org_id, gid)
    members = list(_members(db, g))
    name = g.display_name
    db.query(ScimGroupMember).filter(ScimGroupMember.scim_group_id == g.id).delete()
    db.delete(g)
    db.commit()
    _audit(db, "scim.group.delete", org_id=org_id, group=name)
    refresh_groups(db, members)


def link_group(db: Session, g: ScimGroup, peer_group_id: int | None, actor: int | None = None) -> None:
    g.peer_group_id = peer_group_id
    db.commit()
    _audit(db, "scim.group.link", org_id=g.org_id, actor=actor, group=g.display_name, linked=peer_group_id)
    refresh_groups(db, list(_members(db, g)))


# ── Discovery ────────────────────────────────────────────────────────────────

def service_provider_config() -> dict:
    return {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"],
        "patch": {"supported": True}, "bulk": {"supported": False, "maxOperations": 0, "maxPayloadSize": 0},
        "filter": {"supported": True, "maxResults": 1000}, "changePassword": {"supported": False},
        "sort": {"supported": False}, "etag": {"supported": False},
        "authenticationSchemes": [{"type": "oauthbearertoken", "name": "Bearer token", "primary": True,
                                   "description": "Token nls_ generado en Ajustes → SSO"}],
    }


def resource_types() -> dict:
    types = [{"schemas": ["urn:ietf:params:scim:schemas:core:2.0:ResourceType"], "id": n, "name": n,
              "endpoint": f"/{n}s", "schema": s} for n, s in (("User", USER_SCHEMA), ("Group", GROUP_SCHEMA))]
    return page(types, 1, None)


def schemas() -> dict:
    user = {"id": USER_SCHEMA, "name": "User", "attributes": [
        {"name": n, "type": t, "multiValued": mv, "required": req, "mutability": "readWrite", "returned": "default",
         "uniqueness": u} for n, t, mv, req, u in (("userName", "string", False, True, "server"),
                                                   ("active", "boolean", False, False, "none"),
                                                   ("emails", "complex", True, False, "none"),
                                                   ("externalId", "string", False, False, "none"))]}
    group = {"id": GROUP_SCHEMA, "name": "Group", "attributes": [
        {"name": "displayName", "type": "string", "multiValued": False, "required": True, "mutability": "readWrite",
         "returned": "default", "uniqueness": "none"},
        {"name": "members", "type": "complex", "multiValued": True, "required": False, "mutability": "readWrite",
         "returned": "default", "uniqueness": "none"}]}
    return page([user, group], 1, None)
