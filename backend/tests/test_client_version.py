"""One product version: the hub announces its version and the minimum client version, and
remembers which client version each device runs (from its User-Agent)."""
import pytest

from app.config import settings
from app.models.peer import Peer
from app.models.user import User
from app.routers.client import _client_version
from app.services.auth_service import create_access_token
from app.version import MIN_CLIENT_VERSION, VERSION


@pytest.mark.parametrize("ua, want", [
    ("NETLoom/2.0.0 (Windows NT 10.0)", "2.0.0"),
    ("NetLoom/2.1.0 (Linux; Android 14)", "2.1.0"),
    ("netloom/3.0.0-beta.1 (X11; Linux)", "3.0.0-beta.1"),
    ("Mozilla/5.0", None),
    (None, None),
])
def test_client_version_from_user_agent(ua, want):
    assert _client_version(ua) == want


def test_settings_announce_server_and_minimum_client_version(client):
    body = client.get("/api/v1/client/settings").json()
    assert body["server_version"] == VERSION
    assert body["min_client_version"] == MIN_CLIENT_VERSION
    assert VERSION.split(".")[:1] == MIN_CLIENT_VERSION.split(".")[:1]


def test_minimum_client_version_can_be_raised(client, monkeypatch):
    monkeypatch.setattr(settings, "min_client_version", "2.1.0")
    assert client.get("/api/v1/client/settings").json()["min_client_version"] == "2.1.0"


def test_heartbeat_records_the_client_version(client, db):
    u = User(username="ana", password_hash="x")
    db.add(u)
    db.commit()
    p = Peer(name="ana@local", peer_type="roadwarrior", private_key="k", public_key="ka",
             assigned_ip="100.169.0.11/32", user_id=u.id)
    db.add(p)
    db.commit()
    h = {"Authorization": f"Bearer {create_access_token(u.id, 'netloom-client')}"}

    r = client.post("/api/v1/client/status", headers={**h, "User-Agent": "NETLoom/2.1.0 (Linux; Android 14)"},
                    json={"peer_id": p.id, "tunnel_status": "connected"})
    assert r.status_code == 200
    db.refresh(p)
    assert p.client_version == "2.1.0"

    # A request without a version (curl, an old agent) keeps what the client last reported.
    client.post("/api/v1/client/status", headers={**h, "User-Agent": "curl/8"}, json={"peer_id": p.id, "tunnel_status": "connected"})
    db.refresh(p)
    assert p.client_version == "2.1.0"


def test_heartbeats_are_audited_only_on_changes(client, db):
    from datetime import datetime, timedelta, timezone

    from app.models.audit import AuditLog

    u = User(username="beto", password_hash="x")
    db.add(u)
    db.commit()
    p = Peer(name="beto@local", peer_type="roadwarrior", private_key="k", public_key="kb",
             assigned_ip="100.169.0.12/32", user_id=u.id)
    db.add(p)
    db.commit()
    h = {"Authorization": f"Bearer {create_access_token(u.id, 'netloom-client')}"}

    def beat(status="connected"):
        assert client.post("/api/v1/client/status", headers=h, json={"peer_id": p.id, "tunnel_status": status}).status_code == 200

    def audited():
        return db.query(AuditLog).filter(AuditLog.action == "client.status_report", AuditLog.target_id == p.id).count()

    beat()  # first report: a new connection
    assert audited() == 1
    for _ in range(5):
        beat()  # steady heartbeats
    assert audited() == 1
    beat("disconnected")
    assert audited() == 2

    # After a silence the next report is a new connection again.
    p.last_seen_at = datetime.now(timezone.utc) - timedelta(minutes=10)
    db.commit()
    beat()
    assert audited() == 3
