"""Enrollment keys: an admin creates a key, an unattended machine joins with it."""
import json
from datetime import datetime, timedelta

import pytest

from app.models.enrollment_key import EnrollmentKey
from app.models.group import PeerGroup
from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.models.user import User
from app.models.user_group import UserGroup
from app.services.auth_service import create_access_token, hash_password


@pytest.fixture(autouse=True)
def no_wireguard(monkeypatch):
    from app.services import sync_service, wg_service
    monkeypatch.setattr(wg_service, "apply_config", lambda *a, **k: None)
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda *a, **k: None)


@pytest.fixture
def admin(client, db):
    db.add(ServerConfig(private_key="k", public_key="p", listen_port=51820, address="100.169.0.1/16", endpoint="vpn"))
    user = User(username="root", password_hash=hash_password("secret123"), is_admin=True, must_change_password=False)
    db.add(user)
    db.commit()
    client.cookies.set("netloom_token", create_access_token(user.id))
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"
    return user


def _create(client, **kw):
    r = client.post("/api/enrollment-keys", json={"name": "servidores", **kw})
    assert r.status_code == 201, r.text
    return r.json()


def _enroll(client, key, hostname="web-01"):
    return client.post("/api/v1/client/enroll", json={"key": key, "hostname": hostname, "os": "linux"})


def test_key_is_shown_once_and_only_its_hash_is_stored(client, db, admin):
    created = _create(client)
    assert created["key"].startswith("nlek_") and created["status"] == "active"
    row = db.query(EnrollmentKey).one()
    assert created["key"] not in (row.key_hash, row.key_prefix)
    listed = client.get("/api/enrollment-keys").json()
    assert "key" not in listed[0] and listed[0]["key_prefix"] == created["key"][:11]


def test_machine_joins_and_gets_a_working_client_session(client, db, admin):
    key = _create(client)["key"]
    r = _enroll(client, key)
    assert r.status_code == 201, r.text
    body = r.json()
    machine = db.query(User).filter(User.username == "web-01").one()
    assert machine.auth_source == "machine" and not machine.is_admin
    peer = db.get(Peer, body["device_id"])
    assert peer.user_id == machine.id and peer.os == "linux"
    # The session works on the client API and renews without the key.
    cfg = client.get("/api/v1/client/config", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert cfg.status_code == 200, cfg.text
    assert client.post("/api/v1/client/refresh", json={"refresh_token": body["refresh_token"]}).status_code == 200


def test_single_use_key_works_once(client, db, admin):
    key = _create(client)["key"]
    assert _enroll(client, key, "a").status_code == 201
    r = _enroll(client, key, "b")
    assert r.status_code == 401 and "ya se usó" in r.json()["detail"]
    assert db.query(Peer).count() == 1


def test_reusable_key_respects_max_uses(client, db, admin):
    key = _create(client, reusable=True, max_uses=2)["key"]
    assert _enroll(client, key, "a").status_code == 201
    assert _enroll(client, key, "a").status_code == 201  # same hostname → unique name
    assert _enroll(client, key, "c").status_code == 401
    assert sorted(u for (u,) in db.query(User.username).filter(User.auth_source == "machine")) == ["a", "a-2"]


def test_expired_and_revoked_keys_are_refused(client, db, admin):
    created = _create(client, reusable=True, max_uses=None)
    row = db.query(EnrollmentKey).one()
    row.expires_at = datetime.utcnow() - timedelta(minutes=1)
    db.commit()
    assert "venció" in _enroll(client, created["key"]).json()["detail"]

    other = _create(client, reusable=True)
    assert client.delete(f"/api/enrollment-keys/{other['id']}").status_code == 204
    assert "revocada" in _enroll(client, other["key"]).json()["detail"]
    assert _enroll(client, "nlek_" + "x" * 40).status_code == 401


def test_key_groups_define_the_machine_access(client, db, admin):
    g = PeerGroup(name="servidores")
    db.add(g)
    db.commit()
    key = _create(client, group_ids=[g.id])["key"]
    _enroll(client, key)
    machine = db.query(User).filter(User.username == "web-01").one()
    assert [m.group_id for m in db.query(UserGroup).filter(UserGroup.user_id == machine.id)] == [g.id]
    assert client.post("/api/enrollment-keys", json={"name": "x", "group_ids": [999]}).status_code == 422


def test_machines_are_not_listed_as_people(client, db, admin):
    _enroll(client, _create(client)["key"])
    names = [u["username"] for u in client.get("/api/v1/users").json()]
    assert "web-01" not in names and "root" in names


def test_machine_cannot_sign_in_with_a_password(client, db, admin):
    _enroll(client, _create(client)["key"])
    assert client.post("/api/v1/client/login", json={"username": "web-01", "password": ""}).status_code in (401, 422)
    assert client.post("/api/v1/client/login", json={"username": "web-01", "password": "!no-local-password"}).status_code == 401


def test_admin_only(client, db):
    user = User(username="juan", password_hash=hash_password("secret123"), is_admin=False, must_change_password=False)
    db.add(user)
    db.commit()
    client.cookies.set("netloom_token", create_access_token(user.id))
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"
    assert client.get("/api/enrollment-keys").status_code == 403
    assert client.post("/api/enrollment-keys", json={"name": "x"}).status_code == 403


def test_agent_is_downloadable_without_auth(client):
    r = client.get("/api/v1/client/agent/linux")
    assert r.status_code == 200 and b"NETLOOM_ENROLL_KEY" in r.content


def test_install_info_gives_url_and_pins(client, db, admin, tmp_path, monkeypatch):
    import datetime as dt

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    from app.config import settings

    k = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "vpn")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
            .serial_number(1).not_valid_before(now).not_valid_after(now + dt.timedelta(days=1)).sign(k, hashes.SHA256()))
    path = tmp_path / "server.crt"
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    monkeypatch.setattr(settings, "tls_cert_path", str(path))
    db.query(ServerConfig).one().endpoint = "vpn.example.com:51820"
    db.commit()

    info = client.get("/api/enrollment-keys/install-info").json()
    assert info["client_api_url"] == f"https://vpn.example.com:{settings.client_api_tls_port}"
    import hashlib
    assert info["cert_sha256"] == hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()
    assert info["spki_pin"].startswith("sha256//")
