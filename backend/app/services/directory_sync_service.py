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
    current_groups = {u.id: {g for (g,) in db.query(UserGroup.group_id).filter(UserGroup.user_id == u.id)}
                      for u in active_ad}

    def loses_access(u: User) -> bool:  # disabled, or every group gone
        mappings, disable = planned[u.id]
        if disable:
            return True
        wanted = ad_mapping_service.groups_for_mappings(db, mappings, u.org_id)
        return bool(current_groups[u.id]) and not wanted

    going = [u for u in active_ad if loses_access(u)]
    if not people and db.query(ad_mapping_service.ADGroupMapping).filter_by(enabled=True).count():
        result.error = "El directorio no devolvió a nadie de los grupos mapeados: no se aplicó nada"
        return result
    if len(going) > BRAKE_MIN and len(going) * 2 > len(active_ad):
        result.error = (f"Se desactivarían o quedarían sin grupos {len(going)} de {len(active_ad)} personas de AD "
                        "(más de la mitad): no se aplicó nada")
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


# ── Reading the AD ───────────────────────────────────────────────────────────

NESTED = "1.2.840.113556.1.4.1941"  # LDAP_MATCHING_RULE_IN_CHAIN: members of nested groups too
ACCOUNTDISABLE = 0x2


def _connect(config: dict):
    import ldap3

    from app.services.ad_service import _convert_bind_username_to_dn

    if not config.get("bind_dn") or not config.get("bind_password"):
        raise RuntimeError("La sincronización necesita el usuario de servicio (bind) de Active Directory")
    user = _convert_bind_username_to_dn(config["bind_dn"], config.get("base_dn"))
    last = None
    for host in [config["server"], config.get("server_backup")]:
        if not host:
            continue
        try:
            server = ldap3.Server(host, use_ssl=config["use_ssl"], get_info=ldap3.NONE, connect_timeout=10)
            return ldap3.Connection(server, user=user, password=config["bind_password"], auto_bind=True,
                                    receive_timeout=30, raise_exceptions=True)
        except Exception as e:  # noqa: BLE001 — try the backup server
            last = e
    raise RuntimeError(f"No se pudo conectar al AD: {last}")


def _first(value):
    """ldap3 without schema info returns every attribute as a list."""
    if isinstance(value, (list, tuple)):
        return value[0] if value else None
    return value


def _search(conn, base: str, flt: str, attributes=None, scope: str = "SUBTREE") -> list[dict]:
    """A complete search or an exception: a time limit or a cut page must never look like
    "these people are not in the group" (they would be disabled)."""
    entries = conn.extend.standard.paged_search(base, flt, search_scope=scope, attributes=attributes or [],
                                                paged_size=500, generator=False)
    result = getattr(conn, "result", None) or {}
    if result.get("result") not in (None, 0):
        raise RuntimeError(f"La búsqueda en el AD falló: {result.get('description') or result.get('result')}")
    return [e for e in entries if e.get("type") == "searchResEntry"]


def _group_dn(conn, base_dn: str, dn: str | None, name: str | None) -> str:
    """The group's current DN: the mapped one, or found by name if it moved (as the login does)."""
    from ldap3.utils.conv import escape_filter_chars

    if dn:
        try:
            if _search(conn, dn, "(objectClass=group)", scope="BASE"):
                return dn
        except Exception:  # noqa: BLE001 — noSuchObject: try by name
            pass
    if name:
        found = _search(conn, base_dn, f"(&(objectClass=group)(cn={escape_filter_chars(name)}))")
        if len(found) == 1 and found[0].get("dn"):
            return found[0]["dn"]
    raise RuntimeError(f"No se encontró en el AD el grupo mapeado «{name or dn}»")


def fetch_ad(db: Session, connect=_connect) -> list[DirectoryUser]:
    """Members (nested too) of every enabled mapped group, with their disabled flag.
    Any failed search, or a mapped group that no longer exists, aborts the whole run."""
    from ldap3.utils.conv import escape_filter_chars

    from app.models.group import ADGroupMapping
    from app.services.ad_service import get_ad_config

    config = get_ad_config(db)
    if not config:
        raise RuntimeError("Active Directory no está configurado")
    mappings = db.query(ADGroupMapping).filter(ADGroupMapping.enabled == True).order_by(ADGroupMapping.id).all()  # noqa: E712
    conn = connect(config)
    people: dict[str, DirectoryUser] = {}
    try:
        seen: set[str] = set()
        for m in mappings:
            dn = _group_dn(conn, config["base_dn"], m.ad_group_dn, m.ad_group_name)
            if dn in seen:
                continue
            seen.add(dn)
            flt = f"(&(objectCategory=person)(objectClass=user)(memberOf:{NESTED}:={escape_filter_chars(dn)}))"
            for entry in _search(conn, config["base_dn"], flt, ["sAMAccountName", "userAccountControl"]):
                attrs = entry.get("attributes") or {}
                sam = _first(attrs.get("sAMAccountName"))
                if not sam:
                    continue
                uac = int(_first(attrs.get("userAccountControl")) or 0)
                person = people.setdefault(str(sam).lower(), DirectoryUser(username=str(sam).lower()))
                person.disabled = person.disabled or bool(uac & ACCOUNTDISABLE)
                # both the mapped DN and the name, so matching_mappings finds it as the login does
                person.groups.append({"dn": m.ad_group_dn or dn, "name": m.ad_group_name})
    finally:
        conn.unbind()
    return list(people.values())


# ── Running it ───────────────────────────────────────────────────────────────

def run(db: Session, now: datetime | None = None, fetch=None) -> SyncResult:
    """One sync: read the directory, reconcile, remember the result (shown in the panel)."""
    from app.services.audit_service import log as audit_log

    now = now or _utcnow()
    fetch = fetch or fetch_ad
    try:
        people = fetch(db)
    except Exception as e:  # noqa: BLE001 — the result carries it; the alert shows it
        logger.warning("Directory sync: %s", e)
        result = SyncResult(at=now.isoformat(timespec="seconds"), error=f"No se pudo leer el directorio: {e}")
    else:
        try:
            result = reconcile(db, people, now)
        except Exception as e:  # noqa: BLE001 — stored, so the alert shows it
            logger.exception("Directory sync: could not apply")
            db.rollback()
            result = SyncResult(at=now.isoformat(timespec="seconds"), error=f"No se pudo aplicar la sincronización: {e}")
    cfg = db.query(ServerConfig).first()
    if cfg:
        cfg.ad_sync_last_at = now
        cfg.ad_sync_last_result = json.dumps(asdict(result))
        db.commit()
    audit_log(db, "directory.sync", details=asdict(result))
    return result


def run_if_due(db: Session, now: datetime | None = None, fetch=None) -> SyncResult | None:
    now = now or _utcnow()
    cfg = db.query(ServerConfig).first()
    if not cfg or not cfg.ad_enabled or not cfg.ad_sync_enabled:
        return None
    if cfg.ad_sync_last_at and now - cfg.ad_sync_last_at < timedelta(minutes=cfg.ad_sync_interval_minutes or 60):
        return None
    return run(db, now, fetch)


def last_result(cfg: ServerConfig | None) -> dict | None:
    try:
        return json.loads(cfg.ad_sync_last_result) if cfg and cfg.ad_sync_last_result else None
    except ValueError:
        return None


def last_error(db: Session) -> str | None:
    """The last sync's error while the sync is on (for the alert)."""
    cfg = db.query(ServerConfig).first()
    if not cfg or not cfg.ad_enabled or not cfg.ad_sync_enabled:
        return None
    return (last_result(cfg) or {}).get("error")
