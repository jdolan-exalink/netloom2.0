"""Directory sync with Active Directory: people, their groups and their bajas without waiting
for a login (docs/superpowers/specs/2026-12-15-sync-directorio-design.md).

`reconcile` applies a list of directory people (pure of LDAP, tested); `fetch_ad` builds it from
the AD configured in Settings; the leader runs `run_if_due` from the alert loop.
"""
import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.server_config import ServerConfig
from app.models.user import User
from app.models.user_group import UserGroup

logger = logging.getLogger(__name__)
SOURCE = "directory_sync"
BRAKE_MIN = 3  # the brake ignores tiny directories: disabling 2 of 3 is plausible


@dataclass
class DirectoryUser:
    username: str  # sAMAccountName, lowercase
    disabled: bool = False
    groups: list[dict] = field(default_factory=list)  # [{"dn", "name"}], like the AD login


@dataclass
class SyncResult:
    at: str = ""
    created: int = 0
    updated: int = 0
    disabled: int = 0
    enabled: int = 0
    error: str | None = None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _protected(u: User) -> bool:
    return u.auth_source != "ad" or bool(u.is_superadmin) or u.username == "admin"


def _set_devices(db: Session, user_id: int, enabled: bool) -> None:
    from app.routers.users import _set_owned_peers_enabled
    _set_owned_peers_enabled(db, user_id, enabled)


def _audit(db: Session, action: str, user: User, **details) -> None:
    from app.services.audit_service import log as audit_log
    audit_log(db, action, target_type="user", target_id=user.id,
              details={"username": user.username, "source": SOURCE, **details})


def reconcile(db: Session, people: list[DirectoryUser], now: datetime | None = None) -> SyncResult:
    """Apply the directory's view. Never touches local accounts, superadmins or `admin`."""
    from app.services import ad_mapping_service
    from app.services.auth_service import NO_LOCAL_PASSWORD, revoke_all_user_tokens
    from app.services.sync_service import clear_default_user_peer_groups

    now = now or _utcnow()
    result = SyncResult(at=now.isoformat(timespec="seconds"))
    cfg = db.query(ServerConfig).first()
    require = cfg.ad_require_membership if cfg else True
    by_name = {p.username.lower(): p for p in people}
    ad_users = db.query(User).filter(User.auth_source == "ad").all()

    # Who would be switched off: disabled in AD, or (membership required) out of every group.
    def plan(p: DirectoryUser | None):
        if p is None:
            return [], require  # groups, disable
        mappings = ad_mapping_service.matching_mappings(db, p.groups)
        return mappings, p.disabled or (require and not mappings)

    planned = {u.id: plan(by_name.get(u.username.lower())) for u in ad_users if not _protected(u)}
    active_ad = [u for u in ad_users if not _protected(u) and u.is_active]
    going = [u for u in active_ad if planned[u.id][1]]
    if not people and db.query(ad_mapping_service.ADGroupMapping).filter_by(enabled=True).count():
        result.error = "El directorio no devolvió a nadie de los grupos mapeados: no se aplicó nada"
        return result
    if len(going) > BRAKE_MIN and len(going) * 2 > len(active_ad):
        result.error = (f"Se desactivarían {len(going)} de {len(active_ad)} personas de AD (más de la mitad): "
                        "no se aplicó nada")
        return result

    changed = False
    known = {u.username.lower() for u in db.query(User.username).all()} if people else set()
    for p in people:
        name = p.username.lower()
        if name in known or p.disabled:
            continue
        mappings = ad_mapping_service.matching_mappings(db, p.groups)
        if not mappings:
            continue
        user = User(username=name, password_hash=NO_LOCAL_PASSWORD, auth_source="ad", is_active=True,
                    must_change_password=False, org_id=ad_mapping_service.org_for_mappings(mappings))
        db.add(user)
        db.flush()
        for g in ad_mapping_service.groups_for_mappings(db, mappings, user.org_id):
            db.add(UserGroup(user_id=user.id, group_id=g.id))
        result.created += 1
        changed = True
        _audit(db, "user.create", user)

    for u in ad_users:
        if _protected(u):
            continue
        mappings, disable = planned[u.id]
        wanted = {g.id for g in ad_mapping_service.groups_for_mappings(db, mappings, u.org_id)}
        current = {ug.group_id for ug in db.query(UserGroup).filter(UserGroup.user_id == u.id)}
        if wanted != current:
            clear_default_user_peer_groups(db, u.id)
            db.query(UserGroup).filter(UserGroup.user_id == u.id).delete()
            for gid in wanted:
                db.add(UserGroup(user_id=u.id, group_id=gid))
            result.updated += 1
            changed = True
        if disable and u.is_active:
            u.is_active, u.disabled_by_sync = False, True
            db.commit()
            revoke_all_user_tokens(db, u.id)
            _set_devices(db, u.id, False)
            result.disabled += 1
            changed = True
            _audit(db, "user.disable", u)
        elif not disable and not u.is_active and u.disabled_by_sync:
            u.is_active, u.disabled_by_sync = True, False
            db.commit()
            _set_devices(db, u.id, True)
            result.enabled += 1
            changed = True
            _audit(db, "user.enable", u)
    db.commit()
    if changed:
        from app.services import sync_service
        try:
            sync_service.apply_permission_changes(db)
        except Exception:  # noqa: BLE001 — saved; the next apply retries
            logger.exception("Directory sync: could not apply permissions")
    return result
