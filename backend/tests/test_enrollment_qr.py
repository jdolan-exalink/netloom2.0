"""QR enrollment: a single-use key packed in a netloom://enroll URI for the mobile app."""
import datetime as dt
import hashlib
from urllib.parse import parse_qsl, urlsplit

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app.models.enrollment_key import EnrollmentKey
from app.models.organization import DEFAULT_ORG_ID
from app.models.overlay import Overlay
from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services.auth_service import create_access_token, hash_password
from app.services.enrollment_service import enroll_uri
from app.services.tenancy import ORG_HEADER


@pytest.fixture(autouse=True)
def no_wireguard(monkeypatch):
    from app.services import sync_service, wg_service
    monkeypatch.setattr(wg_service, "apply_config", lambda *a, **k: None)
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda *a, **k: None)


@pytest.fixture
def cert(tmp_path, monkeypatch):
    """A served client-API certificate; returns its SHA-256 (DER) fingerprint."""
    from app.config import settings

    k = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "vpn")])
    now = dt.datetime.now(dt.timezone.utc)
    c = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
         .serial_number(1).not_valid_before(now).not_valid_after(now + dt.timedelta(days=1)).sign(k, hashes.SHA256()))
    path = tmp_path / "server.crt"
    path.write_bytes(c.public_bytes(serialization.Encoding.PEM))
    monkeypatch.setattr(settings, "tls_cert_path", str(path))
    return hashlib.sha256(c.public_bytes(serialization.Encoding.DER)).hexdigest()


def _login(client, user):
    client.cookies.set("netloom_token", create_access_token(user.id))
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"
    client.headers.pop(ORG_HEADER, None)


def _user(db, name, org_id=DEFAULT_ORG_ID, is_admin=True, role="admin", superadmin=False):
    u = User(username=name, password_hash=hash_password("secret123"), is_admin=is_admin, role=role,
             must_change_password=False, org_id=org_id, is_superadmin=superadmin)
    db.add(u)
    db.commit()
    return u


@pytest.fixture
def server(db):
    cfg = ServerConfig(private_key="k", public_key="p", listen_port=51820, address="100.169.0.1/16",
                       endpoint="vpn.example.com:51820")
    db.add(cfg)
    db.commit()
    return cfg


@pytest.fixture
def admin(client, db, server):
    u = _user(db, "root")
    _login(client, u)
    return u


def _overlay(db, name, org_id, n, enabled=True):
    ov = Overlay(name=name, interface_name=f"wg{n}", subnet=f"10.7{n}.0.0/24", address=f"10.7{n}.0.1/24",
                 listen_port=51830 + n, private_key="p", public_key="q", enabled=enabled, org_id=org_id)
    db.add(ov)
    db.commit()
    return ov


def _qr(client, **body):
    return client.post("/api/enrollment-keys/qr", json=body)


def test_payload_fields(client, db, admin, cert):
    from app.config import settings

    r = _qr(client)
    assert r.status_code == 201, r.text
    body = r.json()
    server = f"vpn.example.com:{settings.client_api_tls_port}"
    assert body["server"] == server and body["fingerprint"] == cert and body["net"] == ""
    parts = urlsplit(body["uri"])
    assert (parts.scheme, parts.netloc, parts.path) == ("netloom", "enroll", "")
    q = parse_qsl(parts.query, keep_blank_values=True)
    assert [k for k, _ in q] == ["v", "server", "fp", "key", "net"]
    assert dict(q) == {"v": "1", "server": server, "fp": cert, "key": body["key"], "net": ""}
    assert body["key"].startswith("nlek_")
    assert body["uri"] == enroll_uri(server, cert, body["key"], "")


def test_key_is_single_use_and_expires_in_24h_by_default(client, db, admin, cert):
    body = _qr(client).json()
    row = db.get(EnrollmentKey, body["id"])
    assert row.reusable is False and row.max_uses == 1 and row.org_id == DEFAULT_ORG_ID
    hours = (row.expires_at - row.created_at).total_seconds() / 3600
    assert 23.9 < hours < 24.1
    enroll = lambda h: client.post("/api/v1/client/enroll", json={"key": body["key"], "hostname": h, "os": "android"})
    assert enroll("phone-1").status_code == 201
    second = enroll("phone-2")
    assert second.status_code == 401 and "ya se usó" in second.json()["detail"]
    assert db.query(Peer).count() == 1


def test_expiry_is_configurable_and_bounded(client, db, admin, cert):
    body = _qr(client, expires_in_hours=2, name="Teléfono de Ana").json()
    row = db.get(EnrollmentKey, body["id"])
    assert row.name == "Teléfono de Ana"
    assert 1.9 < (row.expires_at - row.created_at).total_seconds() / 3600 < 2.1
    assert _qr(client, expires_in_hours=0).status_code == 422
    assert _qr(client, expires_in_hours=None).status_code == 422  # a QR key always expires
    assert _qr(client, reusable=True).json()["max_uses"] == 1  # extra fields cannot make it reusable


def test_overlay_name_goes_in_the_uri_and_is_percent_encoded(client, db, admin, cert):
    ov = _overlay(db, "Planta Sur & Co", DEFAULT_ORG_ID, 1)
    body = _qr(client, overlay_id=ov.id).json()
    assert body["net"] == "Planta Sur & Co" and body["overlay_id"] == ov.id
    assert "net=Planta%20Sur%20%26%20Co" in body["uri"]
    assert dict(parse_qsl(urlsplit(body["uri"]).query, keep_blank_values=True))["net"] == "Planta Sur & Co"


def test_overlay_of_another_org_or_disabled_is_refused(client, db, server, cert):
    from app.models.organization import Organization

    other = Organization(name="Beta", slug="beta")
    db.add(other)
    db.commit()
    foreign = _overlay(db, "beta-net", other.id, 2)
    off = _overlay(db, "apagada", DEFAULT_ORG_ID, 3, enabled=False)
    _login(client, _user(db, "admin-default"))
    assert _qr(client, overlay_id=foreign.id).status_code == 422
    assert _qr(client, overlay_id=off.id).status_code == 422
    assert db.query(EnrollmentKey).count() == 0


def test_key_belongs_to_the_admins_org(client, db, server, cert):
    from app.models.organization import Organization

    org = Organization(name="Acme", slug="acme")
    db.add(org)
    db.commit()
    net = _overlay(db, "acme-net", org.id, 4)
    _login(client, _user(db, "admin-acme", org.id))
    body = _qr(client, overlay_id=net.id).json()
    assert db.get(EnrollmentKey, body["id"]).org_id == org.id
    # Another organization's admin neither sees nor revokes it.
    _login(client, _user(db, "admin-default"))
    assert all(k["id"] != body["id"] for k in client.get("/api/enrollment-keys").json())
    assert client.delete(f"/api/enrollment-keys/{body['id']}").status_code == 404
    # The machine joins Acme.
    r = client.post("/api/v1/client/enroll", json={"key": body["key"], "hostname": "tel", "os": "android"})
    assert r.status_code == 201, r.text
    assert db.query(User).filter(User.username == "tel").one().org_id == org.id


def test_only_admins_who_may_write_keys(client, db, server, cert):
    _login(client, _user(db, "juan", is_admin=False))
    assert _qr(client).status_code == 403
    _login(client, _user(db, "lectura", role="viewer"))
    assert _qr(client).status_code == 403
    _login(client, _user(db, "operador", role="operator"))
    assert _qr(client).status_code == 201
    client.cookies.clear()
    assert _qr(client).status_code in (401, 403)
    assert db.query(EnrollmentKey).count() == 1


def test_refused_without_endpoint_or_certificate(client, db, admin, cert, monkeypatch):
    from app.config import settings

    db.query(ServerConfig).one().endpoint = ""
    db.commit()
    r = _qr(client)
    assert r.status_code == 409 and "endpoint" in r.json()["detail"]
    db.query(ServerConfig).one().endpoint = "vpn.example.com"
    db.commit()
    monkeypatch.setattr(settings, "tls_cert_path", "/nonexistent/server.crt")
    assert _qr(client).status_code == 409
    assert db.query(EnrollmentKey).count() == 0  # nothing created that could not be scanned


def test_ipv6_endpoint_and_port_from_settings(client, db, admin, cert):
    cfg = db.query(ServerConfig).one()
    cfg.endpoint = "2001:db8::1"
    cfg.api_https_port = 8443
    db.commit()
    body = _qr(client).json()
    assert body["server"] == "[2001:db8::1]:8443"
    assert "server=%5B2001%3Adb8%3A%3A1%5D%3A8443" in body["uri"]
