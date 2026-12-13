"""GET /metrics: Prometheus text format, protected by a bearer token or an admin session."""
import re
import time

import pytest

from app.config import settings
from app.models.alert import Alert
from app.models.config_revision import ConfigRevision
from app.models.enrollment_key import EnrollmentKey
from app.models.peer import Peer
from app.models.user import User
from app.services import mesh_service, wg_service
from app.services.auth_service import hash_password
from app.services.wg_service import PeerStatus

SAMPLE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{([a-zA-Z_][a-zA-Z0-9_]*="(?:[^"\\]|\\.)*",?)*\})? (-?[0-9.e+]+)$')


@pytest.fixture()
def fleet(db, monkeypatch):
    now = int(time.time())
    peers = [
        Peer(name="ana-laptop", peer_type="roadwarrior", private_key="k", public_key="A=", assigned_ip="100.169.0.2/32",
             config_revision=3, applied_config_revision=3),
        Peer(name='pedro "movil"', peer_type="roadwarrior", private_key="k", public_key="B=", assigned_ip="100.169.0.3/32",
             config_revision=3, applied_config_revision=1),
        Peer(name="viejo", peer_type="roadwarrior", private_key="k", public_key="C=", assigned_ip="100.169.0.4/32",
             is_enabled=False),
        Peer(name="Sucursal Rosario", peer_type="branch_office", private_key="k", public_key="D=",
             assigned_ip="100.169.0.5/32"),
        Peer(name="server", peer_type="server", private_key="k", public_key="S=", assigned_ip="100.169.0.1/32"),
    ]
    db.add_all(peers)
    db.add(ConfigRevision(peer_id=None, revision_number=7, change_type="config_updated"))
    db.add(User(username="juan", password_hash="x"))
    db.add(EnrollmentKey(name="k1", key_hash="h1", key_prefix="nlek_a"))
    db.add(EnrollmentKey(name="k2", key_hash="h2", key_prefix="nlek_b", max_uses=1, uses=1))
    db.add(Alert(key="wg_down", kind="wg_down", severity="critical", message="x"))
    db.commit()
    statuses = {
        "A=": PeerStatus("A=", "1.2.3.4:5", now - 10, 1000, 2000, True),
        "B=": PeerStatus("B=", None, now - 4000, 30, 40, False),
        "D=": PeerStatus("D=", "5.6.7.8:9", now - 20, 5, 6, True),
    }
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda interface="": statuses)
    monkeypatch.setattr(mesh_service, "links", lambda now=None: [(1, 2, "direct"), (1, 4, "relayed"), (2, 4, "direct")])
    return peers


def _login_admin(client, db):
    db.add(User(username="boss", password_hash=hash_password("secret123"), is_admin=True, must_change_password=False))
    db.commit()
    res = client.post("/api/auth/login", json={"username": "boss", "password": "secret123"})
    assert res.status_code == 200, res.text


def _samples(text: str) -> dict[str, float]:
    out = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        m = SAMPLE.match(line)
        assert m, f"unparseable line: {line!r}"
        out[line.rsplit(" ", 1)[0]] = float(m.group(4))
    return out


def test_anonymous_is_denied(client, fleet, monkeypatch):
    monkeypatch.setattr(settings, "metrics_token", "")
    assert client.get("/metrics").status_code == 404
    monkeypatch.setattr(settings, "metrics_token", "s3cret")
    assert client.get("/metrics").status_code == 404


def test_bearer_token(client, fleet, monkeypatch):
    monkeypatch.setattr(settings, "metrics_token", "s3cret")
    ok = client.get("/metrics", headers={"Authorization": "Bearer s3cret"})
    assert ok.status_code == 200
    assert ok.headers["content-type"].startswith("text/plain; version=0.0.4")
    assert client.get("/metrics", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_bearer_rejected_when_no_token_is_configured(client, fleet, monkeypatch):
    monkeypatch.setattr(settings, "metrics_token", "")
    assert client.get("/metrics", headers={"Authorization": "Bearer guess"}).status_code == 401


def test_admin_session(client, db, fleet, monkeypatch):
    monkeypatch.setattr(settings, "metrics_token", "")
    _login_admin(client, db)
    assert client.get("/metrics").status_code == 200


def test_non_admin_session_is_denied(client, db, fleet, monkeypatch):
    monkeypatch.setattr(settings, "metrics_token", "")
    _login_admin(client, db)
    # A session whose account lost admin rights afterwards (non-admins cannot even sign in).
    boss = db.query(User).filter(User.username == "boss").one()
    boss.is_admin = False
    db.commit()
    assert client.get("/metrics").status_code == 404


def test_content_reflects_state(client, fleet, monkeypatch):
    monkeypatch.setattr(settings, "metrics_token", "s3cret")
    text = client.get("/metrics", headers={"Authorization": "Bearer s3cret"}).text
    s = _samples(text)

    for name, kind in [("netloom_build_info", "gauge"), ("netloom_peers_total", "gauge"),
                       ("netloom_peer_receive_bytes_total", "counter"), ("netloom_peer_transmit_bytes_total", "counter"),
                       ("netloom_peer_last_handshake_timestamp_seconds", "gauge"), ("netloom_mesh_links", "gauge"),
                       ("netloom_config_revision", "gauge"), ("netloom_uptime_seconds", "gauge"),
                       ("netloom_users_total", "gauge"), ("netloom_enrollment_keys_active", "gauge")]:
        assert f"# HELP {name} " in text
        assert f"# TYPE {name} {kind}\n" in text

    from app.version import VERSION
    assert s[f'netloom_build_info{{version="{VERSION}"}}'] == 1
    assert s['netloom_peers_total{type="roadwarrior"}'] == 3
    assert s['netloom_peers_total{type="branch_office"}'] == 1
    assert 'netloom_peers_total{type="server"}' not in s
    assert s['netloom_peers_enabled{type="roadwarrior"}'] == 2
    assert s['netloom_peers_connected{type="roadwarrior"}'] == 1
    assert s['netloom_peers_connected{type="branch_office"}'] == 1
    assert s['netloom_peers_config_behind{type="roadwarrior"}'] == 1
    ana = fleet[0]
    assert s[f'netloom_peer_receive_bytes_total{{peer="ana-laptop",id="{ana.id}"}}'] == 1000
    assert s[f'netloom_peer_transmit_bytes_total{{peer="ana-laptop",id="{ana.id}"}}'] == 2000
    # Quotes in names are escaped.
    assert f'netloom_peer_receive_bytes_total{{peer="pedro \\"movil\\"",id="{fleet[1].id}"}}' in s
    assert s['netloom_mesh_links{state="direct"}'] == 2
    assert s['netloom_mesh_links{state="relayed"}'] == 1
    assert s["netloom_config_revision"] == 7
    assert s["netloom_users_total"] == 1
    assert s["netloom_enrollment_keys_active"] == 1
    assert s['netloom_alerts_open{severity="critical"}'] == 1
    assert s["netloom_uptime_seconds"] >= 0
