"""Post-quantum protection (docs/POST-QUANTUM.md): WireGuard preshared keys delivered over the
client API's hybrid post-quantum TLS, only to apps that declare they can use them."""
import base64

import pytest

from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services import mesh_service, wg_service
from app.services.auth_service import create_access_token
from tests.test_mesh import NOW, lab  # noqa: F401  (fixture)


@pytest.fixture
def hub(db, monkeypatch):
    applied = []
    monkeypatch.setattr(wg_service, "apply_config", lambda db: applied.append("full"))
    monkeypatch.setattr(wg_service, "set_peer_psk", lambda iface, pub, psk: applied.append((iface, pub, psk)),
                        raising=False)
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: {})
    db.add(ServerConfig(private_key="s", public_key="spub", listen_port=51820, address="100.169.0.1/16",
                        endpoint="vpn.test"))
    db.commit()
    user = User(username="ana", password_hash="x")
    db.add(user)
    db.commit()
    peer = Peer(name="ana-nb", peer_type="roadwarrior", private_key="k", public_key="ka",
                assigned_ip="100.169.0.11/32", user_id=user.id)
    db.add(peer)
    db.commit()
    headers = {"Authorization": f"Bearer {create_access_token(user.id, 'netloom-client')}"}
    return dict(applied=applied, user=user, peer=peer, headers=headers)


def _beat(client, hub, **extra):
    r = client.post("/api/v1/client/status", headers=hub["headers"],
                    json={"peer_id": hub["peer"].id, "tunnel_status": "connected", **extra})
    assert r.status_code == 200, r.text
    return r


def _is_psk(value):
    return isinstance(value, str) and len(base64.b64decode(value)) == 32


def test_capable_app_gets_a_psk_and_a_new_revision(client, db, hub):
    before = hub["peer"].config_revision
    _beat(client, hub, capabilities=["psk"])
    db.refresh(hub["peer"])
    assert hub["peer"].psk_capable is True
    assert _is_psk(hub["peer"].preshared_key)
    assert hub["peer"].config_revision > before
    assert hub["applied"]  # the hub's WireGuard learns the key


def test_second_heartbeat_keeps_the_same_psk(client, db, hub):
    _beat(client, hub, capabilities=["psk"])
    db.refresh(hub["peer"])
    psk, revision, applies = hub["peer"].preshared_key, hub["peer"].config_revision, len(hub["applied"])
    _beat(client, hub, capabilities=["psk"])
    _beat(client, hub)  # an older app on the same device: the key stays (2.1 apps apply it too)
    db.refresh(hub["peer"])
    assert hub["peer"].preshared_key == psk and hub["peer"].config_revision == revision
    assert len(hub["applied"]) == applies


def test_app_without_the_capability_gets_no_psk(client, db, hub):
    _beat(client, hub)
    _beat(client, hub, capabilities=["something-else"])
    db.refresh(hub["peer"])
    assert hub["peer"].psk_capable is False and hub["peer"].preshared_key is None
    assert not hub["applied"]


def test_capabilities_are_bounded(client, hub):
    r = client.post("/api/v1/client/status", headers=hub["headers"],
                    json={"peer_id": hub["peer"].id, "tunnel_status": "connected", "capabilities": ["x" * 65]})
    assert r.status_code == 422


def test_config_carries_the_psk_only_once_capable(client, db, hub):
    assert client.get("/api/v1/client/config", headers=hub["headers"]).json()["server"].get("preshared_key") is None
    _beat(client, hub, capabilities=["psk"])
    db.refresh(hub["peer"])
    body = client.get("/api/v1/client/config", headers=hub["headers"]).json()
    assert body["server"]["preshared_key"] == hub["peer"].preshared_key


def test_mesh_pair_psk_is_shared_and_needs_both(db, lab):  # noqa: F811
    a, b = lab["a"], lab["b"]
    a.psk_capable = True
    db.commit()
    assert mesh_service.peers_for(db, a, lab["statuses"], now=NOW)[0].preshared_key is None  # beto cannot
    b.psk_capable = True
    db.commit()
    to_b = mesh_service.peers_for(db, a, lab["statuses"], now=NOW)[0].preshared_key
    to_a = mesh_service.peers_for(db, b, lab["statuses"], now=NOW)[0].preshared_key
    assert _is_psk(to_b) and to_b == to_a


def test_mesh_pair_psk_changes_with_a_key_rotation(db, lab):  # noqa: F811
    a, b = lab["a"], lab["b"]
    a.psk_capable = b.psk_capable = True
    db.commit()
    first = mesh_service.peers_for(db, a, lab["statuses"], now=NOW)[0].preshared_key
    assert mesh_service.pair_psk("ka", "kb") == first == mesh_service.pair_psk("kb", "ka")
    assert mesh_service.pair_psk("ka", "kb2") != first


def test_mesh_api_carries_the_pair_psk(client, db, lab, monkeypatch):  # noqa: F811
    u = User(username="ana", password_hash="x")
    db.add(u)
    db.commit()
    for p in (lab["a"], lab["b"]):
        p.user_id = u.id
        p.psk_capable = True
    db.commit()
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: lab["statuses"])
    h = {"Authorization": f"Bearer {create_access_token(u.id, 'netloom-client')}"}
    for p, port in ((lab["a"], 51821), (lab["b"], 51822)):
        client.post("/api/v1/client/mesh/candidates", headers=h,
                    json={"peer_id": p.id, "listen_port": port, "local_endpoints": []})
    body = client.get(f"/api/v1/client/mesh?peer_id={lab['a'].id}", headers=h).json()
    assert _is_psk(body["peers"][0]["preshared_key"])


def test_device_list_shows_post_quantum_protection(client, db, hub):
    from tests.test_overlays import _as, _user
    _beat(client, hub, capabilities=["psk"])
    _as(client, _user(db, "root"))
    row = next(p for p in client.get("/api/peers").json() if p["id"] == hub["peer"].id)
    assert row["pq_protected"] is True


def test_failed_hub_apply_is_undone_and_retried(client, db, hub, monkeypatch):
    """Review I2: the app must never get a key the hub does not use; the next heartbeat retries."""
    def boom(iface, pub, psk):
        raise RuntimeError("wg set failed")
    monkeypatch.setattr(wg_service, "set_peer_psk", boom)
    before = hub["peer"].config_revision
    _beat(client, hub, capabilities=["psk"])
    db.refresh(hub["peer"])
    assert not hub["peer"].psk_capable and hub["peer"].preshared_key is None
    assert client.get("/api/v1/client/config", headers=hub["headers"]).json()["server"].get("preshared_key") is None
    monkeypatch.setattr(wg_service, "set_peer_psk", lambda iface, pub, psk: hub["applied"].append(psk))
    _beat(client, hub, capabilities=["psk"])
    db.refresh(hub["peer"])
    assert hub["peer"].preshared_key and hub["peer"].config_revision > before


def test_only_the_new_peer_is_set_on_the_hub(client, db, hub):
    """Review I7: no full apply per device at rollout; one `wg set` for that peer."""
    _beat(client, hub, capabilities=["psk"])
    db.refresh(hub["peer"])
    assert hub["applied"] == [("wg0", "ka", hub["peer"].preshared_key)]


def test_hub_config_text_carries_the_psk(db, hub):
    from app.services.config_service import generate_server_peer_block
    hub["peer"].preshared_key = "A" * 43 + "="
    db.commit()
    assert "PresharedKey = " + "A" * 43 + "=" in generate_server_peer_block(hub["peer"], ["100.169.0.11/32"])


def test_pending_device_gets_no_key(client, db, hub):
    """Review I1: a device waiting for approval gets neither the private key nor the PSK."""
    _beat(client, hub, capabilities=["psk"])
    hub["peer"].approval_status = "pending"
    db.commit()
    assert client.get("/api/v1/client/config", headers=hub["headers"]).json()["server"].get("preshared_key") is None


def test_pending_device_cannot_turn_the_key_on(client, db, hub):
    hub["peer"].approval_status = "pending"
    db.commit()
    _beat(client, hub, capabilities=["psk"])
    db.refresh(hub["peer"])
    assert hub["peer"].preshared_key is None and not hub["applied"]


def test_pending_device_gets_no_mesh_pair_key(client, db, lab, monkeypatch):  # noqa: F811
    u = User(username="ana", password_hash="x")
    db.add(u)
    db.commit()
    for p in (lab["a"], lab["b"]):
        p.user_id = u.id
        p.psk_capable = True
    lab["a"].approval_status = "pending"
    db.commit()
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: lab["statuses"])
    h = {"Authorization": f"Bearer {create_access_token(u.id, 'netloom-client')}"}
    for p, port in ((lab["a"], 51821), (lab["b"], 51822)):
        client.post("/api/v1/client/mesh/candidates", headers=h,
                    json={"peer_id": p.id, "listen_port": port, "local_endpoints": []})
    body = client.get(f"/api/v1/client/mesh?peer_id={lab['a'].id}", headers=h).json()
    assert all(p.get("preshared_key") is None for p in body["peers"])


def test_new_device_key_drops_the_psk(db, hub):
    """Review I3: rotate-key, regenerate-keys or an approved new key: the old PSK goes away."""
    hub["peer"].preshared_key = "A" * 43 + "="
    hub["peer"].psk_capable = True
    db.commit()
    hub["peer"].public_key = "ka-new"
    db.commit()
    db.refresh(hub["peer"])
    assert hub["peer"].preshared_key is None and not hub["peer"].psk_capable


def test_turning_capable_tells_mesh_partners(client, db, hub, monkeypatch):
    """Review I4: partners re-read /mesh so both ends apply the pair key together."""
    from app.services import client_events
    hub["cfg_mesh"] = db.query(ServerConfig).first()
    hub["cfg_mesh"].mesh_enabled = True
    db.commit()
    sent = []
    real = client_events.emit
    monkeypatch.setattr(client_events, "emit", lambda db, kind, *a, **k: (sent.append(kind), real(db, kind, *a, **k)))
    _beat(client, hub, capabilities=["psk"])
    assert client_events.MESH_CHANGED in sent
    sent.clear()
    _beat(client, hub)  # the app stopped declaring it (downgrade): partners must stop using the pair key
    assert client_events.MESH_CHANGED in sent


def test_heartbeat_without_psk_keeps_hub_key_but_stops_mesh_key(client, db, hub):
    """Review I5: 2.1 apps apply the hub key but not mesh keys."""
    _beat(client, hub, capabilities=["psk"])
    _beat(client, hub)
    db.refresh(hub["peer"])
    assert hub["peer"].psk_capable is False and hub["peer"].preshared_key
    assert client.get("/api/v1/client/config", headers=hub["headers"]).json()["server"]["preshared_key"] == hub["peer"].preshared_key


def test_site_peer_never_gets_a_key(client, db, hub):
    """Review I6: a site owned by a user must not get a PSK through a heartbeat."""
    hub["peer"].peer_type = "branch_office"
    db.commit()
    _beat(client, hub, capabilities=["psk"])
    db.refresh(hub["peer"])
    assert hub["peer"].preshared_key is None and not hub["applied"]
