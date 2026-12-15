"""Route failover between sites (docs/superpowers/specs/2026-12-15-failover-design.md).

A network with a backup site moves to it when the primary has had no WireGuard handshake for
DOWN_AFTER and the backup has; it comes back when the primary has been up for FAILBACK_AFTER, or
at once if the backup drops. The leader runs it in the alert loop. `networks.peer_id` is always the
active gateway, so routes, mesh, firewall and the apps follow without knowing about failover.
"""
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.network import Network
from app.models.peer import Peer

logger = logging.getLogger(__name__)

DOWN_AFTER = timedelta(seconds=180)  # same threshold as "online" in Gateways
FAILBACK_AFTER = timedelta(minutes=5)


@dataclass(frozen=True)
class Failover:
    network_id: int
    network: str
    active: str  # the backup in use
    primary: str
    since: datetime | None
    org_id: int | None = None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _handshake(statuses: dict, peer: Peer) -> datetime | None:
    st = statuses.get(peer.public_key)
    if not st or not st.last_handshake:
        return None
    return datetime.fromtimestamp(st.last_handshake, timezone.utc).replace(tzinfo=None)


def _up(peer: Peer | None, statuses: dict, now: datetime) -> bool:
    if peer is None or not peer.is_enabled or peer.revoked_at is not None:
        return False
    hs = _handshake(statuses, peer)
    return hs is not None and now - hs <= DOWN_AFTER


REHANDSHAKE = timedelta(seconds=130)  # WireGuard renews the handshake every 120 s on a live tunnel


def _rehandshaked(peer: Peer, statuses: dict, up_since: datetime) -> bool:
    """Stable, not a one-off: the primary handshook again late in the waiting window (a site that
    came up, rehandshook once and died still looks 'fresh' for 180 s)."""
    hs = _handshake(statuses, peer)
    return hs is not None and hs >= up_since + FAILBACK_AFTER - REHANDSHAKE


def _switch(db: Session, net: Network, to_id: int, now: datetime, failback: bool) -> None:
    from app.services.audit_service import log as audit_log
    from app.services.network_service import _sync_owned_subnets

    from_id = net.peer_id
    if failback:
        net.failover_from_peer_id = net.failover_at = None
    else:
        net.failover_from_peer_id, net.failover_at = from_id, now
    net.primary_up_since = None
    net.peer_id = to_id
    _sync_owned_subnets(db, from_id)
    _sync_owned_subnets(db, to_id)
    db.commit()
    audit_log(db, "network.failback" if failback else "network.failover", target_type="network",
              target_id=net.id, details={"network": net.name, "from": from_id, "to": to_id})


def run_once(db: Session, now: datetime | None = None, statuses: dict | None = None) -> list[int]:
    """Evaluate every network with a backup (or still on one). Returns the ids that changed."""
    now = now or _utcnow()
    nets = db.query(Network).filter(or_(Network.backup_peer_id.isnot(None),
                                        Network.failover_from_peer_id.isnot(None))).order_by(Network.id).all()
    if not nets:
        return []
    if statuses is None:
        from app.services import wg_service
        try:
            statuses = wg_service.get_peer_statuses()
        except Exception:  # noqa: BLE001 — no wg: nothing can be judged
            logger.exception("Route failover: could not read WireGuard status")
            return []
    changed = []
    for net in nets:
        on_backup = net.failover_from_peer_id is not None
        if not on_backup and net.backup_peer_id == net.peer_id:
            net.backup_peer_id = None  # the primary was deleted while failed over: nothing to fail over to
            db.commit()
            continue
        primary_id = net.failover_from_peer_id if on_backup else net.peer_id
        primary = db.get(Peer, primary_id) if primary_id else None
        if not on_backup and (primary is None or primary.peer_type != "branch_office" or net.gateway_ip):
            net.backup_peer_id = None  # a backup only applies while the gateway is a site
            db.commit()
            continue
        backup = db.get(Peer, net.backup_peer_id) if net.backup_peer_id else None
        primary_up, backup_up = _up(primary, statuses, now), _up(backup, statuses, now)
        if not on_backup:
            if not primary_up and backup_up:
                _switch(db, net, backup.id, now, failback=False)
                changed.append(net.id)
            continue
        if not primary_up:
            if net.primary_up_since is not None:
                net.primary_up_since = None
                db.commit()
            continue
        if not backup_up:  # the backup dropped (or was cleared): back at once
            _switch(db, net, primary.id, now, failback=True)
            changed.append(net.id)
        elif net.primary_up_since is None:
            net.primary_up_since = now
            db.commit()
        elif now - net.primary_up_since >= FAILBACK_AFTER and _rehandshaked(primary, statuses, net.primary_up_since):
            _switch(db, net, primary.id, now, failback=True)
            changed.append(net.id)
    if changed:
        _apply(db)
    return changed


def _apply(db: Session) -> None:
    from app.services import wg_service
    from app.services.peer_service import _bump_config_changed

    _bump_config_changed(db)
    db.commit()
    try:
        wg_service.apply_config(db)  # hub AllowedIPs, routes, revisions for the apps and the mesh
    except Exception:  # noqa: BLE001 — saved; the next apply retries
        logger.exception("Route failover: could not apply the new gateway")


def active(db: Session) -> list[Failover]:
    """Networks on their backup site now (for the alert)."""
    out = []
    for net in db.query(Network).filter(Network.failover_from_peer_id.isnot(None)).order_by(Network.id).all():
        a, p = db.get(Peer, net.peer_id) if net.peer_id else None, db.get(Peer, net.failover_from_peer_id)
        out.append(Failover(net.id, net.name, a.name if a else "?", p.name if p else "?", net.failover_at, net.org_id))
    return out
