import json
from datetime import datetime, timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.connection_log import ConnectionLog
from app.models.peer import Peer


def log_connection(
    db: Session,
    event_type: str,
    message: str,
    peer_id: int | None = None,
    peer_name: str | None = None,
    peer_ip: str | None = None,
    severity: str = "info",
    details: dict | None = None,
    source_ip: str | None = None,
    duration_ms: int | None = None,
) -> ConnectionLog:
    """Log a WireGuard connection event (in the device's organization; system events: Default)."""
    from app.models.organization import DEFAULT_ORG_ID

    owner = db.get(Peer, peer_id) if peer_id is not None else None
    entry = ConnectionLog(
        org_id=owner.org_id if owner is not None and owner.org_id else DEFAULT_ORG_ID,
        peer_id=peer_id,
        peer_name=peer_name,
        peer_ip=peer_ip,
        event_type=event_type,
        severity=severity,
        message=message,
        details=json.dumps(details) if details else None,
        source_ip=source_ip,
        duration_ms=duration_ms,
    )
    db.add(entry)
    from app.services import event_export_service

    event_export_service.enqueue_connection(db, entry)  # same transaction; never raises (docs/SIEM.md)
    db.commit()
    db.refresh(entry)
    return entry


def list_logs(
    db: Session,
    limit: int = 100,
    offset: int = 0,
    event_type: str | None = None,
    severity: str | None = None,
    peer_id: int | None = None,
    scope=None,
) -> list[ConnectionLog]:
    """List connection logs with optional filters."""
    query = scope_logs(db.query(ConnectionLog), scope).order_by(ConnectionLog.timestamp.desc())
    if event_type:
        query = query.filter(ConnectionLog.event_type == event_type)
    if severity:
        query = query.filter(ConnectionLog.severity == severity)
    if peer_id:
        query = query.filter(ConnectionLog.peer_id == peer_id)
    return query.offset(offset).limit(limit).all()


def scope_logs(query, scope):
    """Organization admins see their devices' events; system events are for superadmins."""
    if scope is None:
        return query
    if scope.org_id is not None:
        query = query.filter(ConnectionLog.org_id == scope.org_id)
    if not scope.is_superadmin:
        query = query.filter(ConnectionLog.peer_id.isnot(None))
    return query


def get_stats(db: Session, scope=None) -> dict:
    """Get connection statistics and health overview."""
    # Count by type
    type_counts = scope_logs(db.query(
        ConnectionLog.event_type,
        func.count(ConnectionLog.id)
    ), scope).group_by(ConnectionLog.event_type).all()

    # Count by severity
    severity_counts = scope_logs(db.query(
        ConnectionLog.severity,
        func.count(ConnectionLog.id)
    ), scope).group_by(ConnectionLog.severity).all()

    # Recent errors (last 24h)
    cutoff = datetime.now() - timedelta(hours=24)
    recent_errors = scope_logs(db.query(ConnectionLog), scope).filter(
        ConnectionLog.severity.in_(["error", "critical"]),
        ConnectionLog.timestamp >= cutoff,
    ).order_by(ConnectionLog.timestamp.desc()).limit(20).all()

    # Peers with errors
    peer_errors = {}
    for log in recent_errors:
        if log.peer_id:
            if log.peer_id not in peer_errors:
                peer_errors[log.peer_id] = {
                    "peer_id": log.peer_id,
                    "peer_name": log.peer_name,
                    "error_count": 0,
                    "last_error": log.timestamp.isoformat(),
                    "last_message": log.message,
                }
            peer_errors[log.peer_id]["error_count"] += 1

    # Online/offline among enabled, non-server peers (same rule as the dashboard).
    from app.services import wg_service  # local import: wg_service imports this module

    statuses = wg_service.get_peer_statuses()
    peers_q = db.query(Peer).filter(Peer.peer_type != "server", Peer.is_enabled == True)  # noqa: E712
    if scope is not None and scope.org_id is not None:
        peers_q = peers_q.filter(Peer.org_id == scope.org_id)
    enabled = peers_q.all()
    online = sum(1 for p in enabled if (st := statuses.get(p.public_key)) and st.is_online)

    return {
        "total_events": scope_logs(db.query(ConnectionLog), scope).count(),
        "online_peers": online,
        "offline_peers": len(enabled) - online,
        "events_by_type": {row[0]: row[1] for row in type_counts},
        "events_by_severity": {row[0]: row[1] for row in severity_counts},
        "peers_with_errors": list(peer_errors.values()),
    }


def sync_peer_status_logs(db: Session) -> None:
    """
    Check current peer statuses and log any disconnections or issues.
    Call this periodically to detect connection problems.
    """
    from app.services.wg_service import get_peer_statuses, ONLINE_THRESHOLD_SECONDS
    import time

    peers = db.query(Peer).filter(Peer.is_enabled == True).all()
    wg_statuses = get_peer_statuses()

    now = int(time.time())

    for peer in peers:
        status = wg_statuses.get(peer.public_key)
        if not status:
            # Peer not in wg output - might be disconnected
            continue

        if not status.is_online and status.last_handshake > 0:
            # Was connected but now offline
            time_since_hs = now - status.last_handshake
            log_connection(
                db=db,
                event_type="disconnect",
                message=f"Peer '{peer.name}' appears disconnected (last handshake {time_since_hs}s ago)",
                peer_id=peer.id,
                peer_name=peer.name,
                peer_ip=peer.assigned_ip,
                severity="warning",
                details={
                    "last_handshake": status.last_handshake,
                    "time_since_handshake": time_since_hs,
                    "threshold": ONLINE_THRESHOLD_SECONDS,
                    "endpoint": status.endpoint,
                },
                source_ip=status.endpoint,
            )
        elif status.is_online and status.last_handshake > 0:
            # Peer is online - log handshake
            log_connection(
                db=db,
                event_type="handshake",
                message=f"Peer '{peer.name}' connected (handshake {now - status.last_handshake}s ago)",
                peer_id=peer.id,
                peer_name=peer.name,
                peer_ip=peer.assigned_ip,
                severity="info",
                details={
                    "last_handshake": status.last_handshake,
                    "endpoint": status.endpoint,
                    "rx_bytes": status.rx_bytes,
                    "tx_bytes": status.tx_bytes,
                },
                source_ip=status.endpoint,
            )
