"""The device editor exposes every field it shows, so PATCH /api/peers/{id} has to keep them."""
import pytest

from app.dependencies import require_password_changed
from app.main import app
from app.models.group import PeerGroup, PeerGroupMember
from app.models.network import Network
from app.models.peer import Peer
from app.models.user import User


@pytest.fixture()
def api(client, db):
    admin = User(username="root", password_hash="x", is_admin=True)
    db.add(admin)
    db.commit()
    app.dependency_overrides[require_password_changed] = lambda: admin
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"
    yield client
    app.dependency_overrides.pop(require_password_changed, None)


@pytest.fixture()
def laptop(db):
    peer = Peer(name="amalia", peer_type="roadwarrior", device_type="laptop", tunnel_mode="split",
                private_key="R" * 43 + "=", public_key="L" * 43 + "=", assigned_ip="100.169.0.9/32")
    db.add(peer)
    db.commit()
    return peer


def test_edit_keeps_every_field_the_editor_shows(api, db, laptop):
    lan = Network(name="Planta", subnet="10.10.10.0/24")
    db.add(lan)
    db.commit()

    res = api.patch(f"/api/peers/{laptop.id}", json={
        "name": "amalia-notebook",
        "description": "Equipamiento de viaje",
        "device_type": "server",
        "network_id": lan.id,
        "dns": "10.10.10.10",
        "tunnel_mode": "full",
        "persistent_keepalive": 45,
    })
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["name"] == "amalia-notebook"
    assert body["description"] == "Equipamiento de viaje"
    assert body["device_type"] == "server"
    assert body["network_id"] == lan.id
    assert body["dns"] == "10.10.10.10"
    assert body["tunnel_mode"] == "full"
    assert body["persistent_keepalive"] == 45

    db.refresh(laptop)
    assert laptop.network_id == lan.id and laptop.tunnel_mode == "full"


def test_edit_can_clear_the_lan_association(api, db, laptop):
    lan = Network(name="Planta", subnet="10.10.10.0/24")
    lan2 = Network(name="Ventas", subnet="10.10.20.0/24")
    db.add_all([lan, lan2])
    laptop.network_id = lan.id
    db.commit()

    assert api.patch(f"/api/peers/{laptop.id}", json={"network_id": lan2.id}).json()["network_id"] == lan2.id
    cleared = api.patch(f"/api/peers/{laptop.id}", json={"network_id": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["network_id"] is None


def test_edit_rejects_a_network_that_does_not_exist(api, laptop):
    res = api.patch(f"/api/peers/{laptop.id}", json={"network_id": 4242})
    assert res.status_code == 422
    assert "4242" in res.json()["detail"]


def test_edit_replaces_the_groups_the_editor_saves(api, db, laptop):
    soporte = PeerGroup(name="soporte")
    db.add(soporte)
    db.commit()
    db.add(PeerGroupMember(peer_id=laptop.id, group_id=soporte.id))
    db.commit()

    res = api.post(f"/api/peers/{laptop.id}/groups", json={"peer_ids": []})
    assert res.status_code == 200, res.text
    assert res.json()["group_ids"] == []

    res = api.post(f"/api/peers/{laptop.id}/groups", json={"peer_ids": [soporte.id]})
    assert res.json()["group_ids"] == [soporte.id]


def test_access_overrides_round_trip_through_the_permissions_summary(api, db, laptop, monkeypatch):
    # Applying rules needs iptables; the editor only cares that the override is stored.
    from app.services import sync_service
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda _db: None)

    lan = Network(name="Planta", subnet="10.10.10.0/24")
    db.add(lan)
    db.commit()

    res = api.post(f"/api/peers/{laptop.id}/overrides",
                   json={"network_id": lan.id, "action": "deny", "reason": "mantenimiento"})
    assert res.status_code == 200, res.text

    overrides = api.get(f"/api/peers/{laptop.id}/permissions").json()["overrides"]
    assert overrides == [{"network_id": lan.id, "network_name": "Planta",
                          "subnet": "10.10.10.0/24", "action": "deny"}]

    # The editor lists the same override it just created, not a duplicate.
    api.post(f"/api/peers/{laptop.id}/overrides", json={"network_id": lan.id, "action": "allow"})
    overrides = api.get(f"/api/peers/{laptop.id}/permissions").json()["overrides"]
    assert len(overrides) == 1 and overrides[0]["action"] == "allow"

    assert api.delete(f"/api/peers/{laptop.id}/overrides/{lan.id}").status_code == 204
    assert api.get(f"/api/peers/{laptop.id}/permissions").json()["overrides"] == []
