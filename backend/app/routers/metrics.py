"""Prometheus metrics (text exposition format 0.0.4), written by hand to avoid a dependency.

Access: `Authorization: Bearer $NETLOOM_METRICS_TOKEN` when the token is configured, or a
logged-in admin session. Anything else gets 404 (401 for a wrong bearer token).
"""
from __future__ import annotations

import hmac
import time
from collections import Counter, defaultdict

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.version import VERSION

router = APIRouter(tags=["metrics"])

PROCESS_START = time.time()
CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


def _escape(value: object) -> str:
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


class _Writer:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def metric(self, name: str, kind: str, help_text: str, samples: list[tuple[dict, float]]) -> None:
        self.lines.append(f"# HELP {name} {help_text}")
        self.lines.append(f"# TYPE {name} {kind}")
        for labels, value in samples:
            if labels:
                lbl = ",".join(f'{k}="{_escape(v)}"' for k, v in labels.items())
                self.lines.append(f"{name}{{{lbl}}} {_num(value)}")
            else:
                self.lines.append(f"{name} {_num(value)}")

    def text(self) -> str:
        return "\n".join(self.lines) + "\n"


def _num(v: float) -> str:
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, int) or float(v).is_integer():
        return str(int(v))
    return repr(float(v))


def _authorized(request: Request, db: Session) -> None:
    auth = request.headers.get("authorization", "")
    token = settings.metrics_token
    if auth.lower().startswith("bearer "):
        given = auth[7:].strip()
        if token and hmac.compare_digest(given.encode(), token.encode()):
            return
        raise HTTPException(status_code=401, detail="Invalid metrics token",
                            headers={"WWW-Authenticate": "Bearer"})

    session = request.cookies.get("netloom_token")
    if session:
        from app.models.user import User
        from app.services.auth_service import DASHBOARD, verify_token

        user_id = verify_token(session, DASHBOARD)
        user = db.query(User).filter(User.id == user_id).first() if user_id is not None else None
        if user and user.is_active and user.is_admin and user.is_superadmin:  # global: superadmins only
            return
    raise HTTPException(status_code=404, detail="Not Found")


def render(db: Session) -> str:
    from app.models.alert import Alert
    from app.models.config_revision import ConfigRevision
    from app.models.enrollment_key import EnrollmentKey
    from app.models.peer import Peer
    from app.models.user import User
    from app.services import enrollment_service, mesh_service, wg_service

    w = _Writer()
    w.metric("netloom_build_info", "gauge", "NetLoom build information.", [({"version": VERSION}, 1)])
    w.metric("netloom_uptime_seconds", "gauge", "Seconds since the NetLoom process started.",
             [({}, round(time.time() - PROCESS_START, 3))])

    statuses = wg_service.get_peer_statuses()
    peers = db.query(Peer).filter(Peer.peer_type != "server").all()
    total: Counter[str] = Counter()
    enabled: Counter[str] = Counter()
    connected: Counter[str] = Counter()
    drift: Counter[str] = Counter()
    for p in peers:
        total[p.peer_type] += 1
        if p.is_enabled:
            enabled[p.peer_type] += 1
            st = statuses.get(p.public_key)
            if st and st.is_online:
                connected[p.peer_type] += 1
            if p.applied_config_revision is not None and p.applied_config_revision < (p.config_revision or 0):
                drift[p.peer_type] += 1
    types = sorted(set(total) | {"roadwarrior", "branch_office"})

    w.metric("netloom_peers_total", "gauge", "Peers (devices and sites) by type.", [({"type": t}, total[t]) for t in types])
    w.metric("netloom_peers_enabled", "gauge", "Enabled peers by type.", [({"type": t}, enabled[t]) for t in types])
    w.metric("netloom_peers_connected", "gauge",
             f"Enabled peers with a handshake in the last {wg_service.ONLINE_THRESHOLD_SECONDS} seconds, by type.",
             [({"type": t}, connected[t]) for t in types])
    w.metric("netloom_peers_config_behind", "gauge",
             "Enabled peers whose applied configuration revision is behind the current one, by type.",
             [({"type": t}, drift[t]) for t in types])

    # Multi-network: peers per VPN overlay ("default" is wg0).
    from app.models.overlay import Overlay
    overlay_names = {o.id: o.name for o in db.query(Overlay).all()}
    if overlay_names:
        per_overlay: Counter[str] = Counter({"default": 0, **{n: 0 for n in overlay_names.values()}})
        for p in peers:
            per_overlay[overlay_names.get(p.overlay_id, "default")] += 1
        w.metric("netloom_overlay_peers", "gauge", "Peers by VPN overlay.",
                 [({"overlay": n}, per_overlay[n]) for n in sorted(per_overlay)])

    rx, tx, hs = [], [], []
    for p in sorted(peers, key=lambda x: x.id):
        st = statuses.get(p.public_key)
        if not st:
            continue
        labels = {"peer": p.name, "id": p.id}
        rx.append((labels, st.rx_bytes))
        tx.append((labels, st.tx_bytes))
        hs.append((labels, st.last_handshake))
    w.metric("netloom_peer_receive_bytes_total", "counter", "Bytes received from the peer (wg show).", rx)
    w.metric("netloom_peer_transmit_bytes_total", "counter", "Bytes sent to the peer (wg show).", tx)
    w.metric("netloom_peer_last_handshake_timestamp_seconds", "gauge",
             "Unix time of the peer's latest WireGuard handshake (0 = never).", hs)

    links = Counter(state for _, _, state in mesh_service.links())
    w.metric("netloom_mesh_links", "gauge", "Mesh links reported by agents, by state.",
             [({"state": s}, links[s]) for s in ("direct", "relayed")])

    revision = db.query(func.max(ConfigRevision.revision_number)).scalar() or 0
    w.metric("netloom_config_revision", "gauge", "Latest configuration revision number.", [({}, revision)])
    w.metric("netloom_users_total", "gauge", "User accounts.", [({}, db.query(User).count())])
    active_keys = sum(1 for k in db.query(EnrollmentKey).all() if enrollment_service.status_of(k) == "active")
    w.metric("netloom_enrollment_keys_active", "gauge", "Enrollment keys that can still be used.", [({}, active_keys)])

    open_by_sev: defaultdict[str, int] = defaultdict(int)
    for (sev, n) in db.query(Alert.severity, func.count(Alert.id)).filter(Alert.resolved_at.is_(None)).group_by(Alert.severity):
        open_by_sev[sev] = n
    w.metric("netloom_alerts_open", "gauge", "Open alerts by severity.",
             [({"severity": s}, open_by_sev[s]) for s in ("info", "warning", "critical")])
    return w.text()


@router.get("/metrics", include_in_schema=False)
def metrics(request: Request, db: Session = Depends(get_db)):
    _authorized(request, db)
    return PlainTextResponse(render(db), media_type=CONTENT_TYPE)
