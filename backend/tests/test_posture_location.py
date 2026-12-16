"""Posture by location, network range and running process (docs/CLIENT_API.md, "Device posture")."""
import json
import os
from datetime import datetime, timedelta, timezone

import pytest

from app.config import settings
from app.services import geoip_service
from tests import mmdb_writer

NOW = datetime.now(timezone.utc).replace(tzinfo=None)
AR_NET, UY_NET, AR6_NET = "181.10.0.0/16", "167.56.0.0/16", "2800:a0::/32"
AR_IP, UY_IP, US_IP, AR6_IP = "181.10.20.30", "167.56.1.2", "8.8.8.8", "2800:a0::5"


@pytest.fixture
def geoip(tmp_path, monkeypatch):
    """A country database with Argentina and Uruguay; 8.8.8.8 is not in it."""
    path = tmp_path / "country.mmdb"
    mmdb_writer.write(path, {AR_NET: "AR", UY_NET: "UY", AR6_NET: "AR"})
    monkeypatch.setattr(settings, "geoip_db_path", str(path))
    geoip_service.reset()
    yield path
    geoip_service.reset()


@pytest.fixture
def no_geoip(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "geoip_db_path", str(tmp_path / "missing.mmdb"))
    geoip_service.reset()
    yield
    geoip_service.reset()


# --- Task 1: GeoIP ----------------------------------------------------------------------------

def test_lookup_finds_the_country(geoip):
    assert geoip_service.lookup(AR_IP) == ("AR", None)
    assert geoip_service.lookup(UY_IP) == ("UY", None)
    assert geoip_service.lookup(AR6_IP) == ("AR", None)
    assert geoip_service.lookup(US_IP) == (None, "not_found")


def test_private_cgnat_and_missing_ips_are_unknown(geoip):
    assert geoip_service.lookup("192.168.1.10") == (None, "not_public")
    assert geoip_service.lookup("100.64.3.4") == (None, "not_public")  # CGNAT
    assert geoip_service.lookup("127.0.0.1") == (None, "not_public")  # the TLS relay
    assert geoip_service.lookup(None) == (None, "no_ip")
    assert geoip_service.lookup("nonsense") == (None, "no_ip")


def test_without_a_database_everything_is_unknown(no_geoip):
    assert geoip_service.lookup(AR_IP) == (None, "no_database")
    st = geoip_service.status()
    assert st["loaded"] is False and st["build_date"] is None and st["path"].endswith("missing.mmdb")


def test_a_broken_file_is_reported(tmp_path, monkeypatch):
    path = tmp_path / "broken.mmdb"
    path.write_bytes(b"not a database")
    monkeypatch.setattr(settings, "geoip_db_path", str(path))
    geoip_service.reset()
    st = geoip_service.status()
    assert st["loaded"] is False and st["error"]
    assert geoip_service.lookup(AR_IP) == (None, "no_database")
    geoip_service.reset()


def test_status_shows_type_and_build_date(geoip):
    st = geoip_service.status()
    assert st["loaded"] is True and st["database_type"] == "GeoLite2-Country"
    assert st["build_date"] == "2025-12-16"


def test_default_path_is_next_to_the_database(monkeypatch):
    monkeypatch.setattr(settings, "geoip_db_path", "")
    monkeypatch.setattr(settings, "db_path", "/srv/netloom/data/netloom.db")
    assert geoip_service.db_path() == "/srv/netloom/data/geoip-country.mmdb"


def test_reload_when_the_file_changes(geoip):
    assert geoip_service.reload_if_changed() is True  # first look
    assert geoip_service.reload_if_changed() is False
    mmdb_writer.write(geoip, {AR_NET: "UY"}, build_epoch=1_765_929_600)
    os.utime(geoip, (1, 1))  # a different mtime even within the same second
    assert geoip_service.reload_if_changed() is True
    assert geoip_service.lookup(AR_IP) == ("UY", None)
    assert geoip_service.status()["build_date"] == "2025-12-17"


def test_public_ip_parses_endpoints():
    assert geoip_service.public_ip("181.10.20.30:51820") == "181.10.20.30"
    assert geoip_service.public_ip("[2800:a0::5]:51820") == "2800:a0::5"
    assert geoip_service.public_ip("::ffff:181.10.20.30") == "181.10.20.30"
    assert geoip_service.public_ip("127.0.0.1:40000") is None
    assert geoip_service.public_ip("10.0.0.2") is None
    assert geoip_service.public_ip(None) is None


# --- Task 2: evaluation -----------------------------------------------------------------------

from app.models.posture_check import PostureCheck  # noqa: E402
from app.services import posture_service  # noqa: E402
from app.services.posture_service import Source  # noqa: E402

GOOD = {"os": "windows", "os_version": "10.0.22631", "disk_encrypted": True}


def _eval(check, report=GOOD, source=None, at=NOW):
    status, failures = posture_service.evaluate(check, report, at, NOW, source=source)
    return status, [(f["check"], f["message"]) for f in failures]


def test_location_allow_list():
    check = PostureCheck(name="x", location={"action": "allow", "countries": ["AR", "UY"]})
    assert _eval(check, source=Source(AR_IP, "AR", None)) == ("ok", [])
    status, failures = _eval(check, source=Source(US_IP, "US", None))
    assert status == "failing" and failures == [("location", "País US (IP 8.8.8.8) fuera de los permitidos")]


def test_location_deny_list():
    check = PostureCheck(name="x", location={"action": "deny", "countries": ["US"]})
    assert _eval(check, source=Source(AR_IP, "AR", None)) == ("ok", [])
    assert _eval(check, source=Source(US_IP, "US", None))[1] == [("location", "País US (IP 8.8.8.8) bloqueado")]


@pytest.mark.parametrize("source, why", [
    (None, "Ubicación: sin dato (no se conoce la IP pública del equipo)"),
    (Source(None, None, "no_ip"), "Ubicación: sin dato (no se conoce la IP pública del equipo)"),
    (Source("100.64.1.1", None, "not_public"), "Ubicación: sin dato (la IP 100.64.1.1 no es pública)"),
    (Source(AR_IP, None, "no_database"), "Ubicación: sin dato (no hay base GeoIP cargada)"),
    (Source(US_IP, None, "not_found"), "Ubicación: sin dato (la IP 8.8.8.8 no figura en la base GeoIP)"),
])
def test_unknown_location_fails_both_ways(source, why):
    for action in ("allow", "deny"):
        check = PostureCheck(name="x", location={"action": action, "countries": ["AR"]})
        assert _eval(check, source=source) == ("failing", [("location", why)])


def test_public_ip_ranges():
    allow = PostureCheck(name="x", network={"public": {"action": "allow", "cidrs": ["181.10.0.0/16"]}})
    deny = PostureCheck(name="x", network={"public": {"action": "deny", "cidrs": ["181.10.0.0/16"]}})
    assert _eval(allow, source=Source(AR_IP, "AR", None)) == ("ok", [])
    assert _eval(allow, source=Source(US_IP, "US", None))[1] == [
        ("network_public", "IP pública 8.8.8.8 fuera de los rangos permitidos")]
    assert _eval(deny, source=Source(US_IP, "US", None)) == ("ok", [])
    assert _eval(deny, source=Source(AR_IP, "AR", None))[1] == [
        ("network_public", "IP pública 181.10.20.30 en un rango bloqueado (181.10.0.0/16)")]
    for check in (allow, deny):
        assert _eval(check, source=Source(None, None, "no_ip"))[1] == [
            ("network_public", "IP pública: sin dato")]


def test_local_networks_allow_needs_one_inside_a_range():
    check = PostureCheck(name="x", network={"local": {"action": "allow", "cidrs": ["10.20.0.0/16"]}})
    assert _eval(check, {**GOOD, "local_networks": ["192.168.1.0/24", "10.20.5.0/24"]}) == ("ok", [])
    # Overlapping but wider than the range is not inside it.
    assert _eval(check, {**GOOD, "local_networks": ["10.0.0.0/8"]})[1] == [
        ("network_local", "Ninguna red local (10.0.0.0/8) está en los rangos permitidos")]
    assert _eval(check, {**GOOD, "local_networks": []})[1] == [
        ("network_local", "Ninguna red local está en los rangos permitidos")]
    assert _eval(check, GOOD)[1] == [("network_local", "Redes locales: sin dato (la app no las informa)")]


def test_local_networks_deny_fails_on_any_overlap():
    check = PostureCheck(name="x", network={"local": {"action": "deny", "cidrs": ["192.168.50.0/24"]}})
    assert _eval(check, {**GOOD, "local_networks": ["10.20.5.0/24"]}) == ("ok", [])
    assert _eval(check, {**GOOD, "local_networks": []}) == ("ok", [])
    assert _eval(check, {**GOOD, "local_networks": ["192.168.0.0/16"]})[1] == [
        ("network_local", "Red local 192.168.0.0/16 en un rango bloqueado (192.168.50.0/24)")]
    assert _eval(check, GOOD)[1] == [("network_local", "Redes locales: sin dato (la app no las informa)")]


def test_processes_must_all_run_on_the_device_platform():
    edr = "C:\\Program Files\\EDR\\agent.exe"
    check = PostureCheck(name="x", processes={"windows": [edr, "backup.exe"], "macos": ["EDRAgent"]})
    running = {**GOOD, "processes": {edr: True, "backup.exe": True}}
    assert _eval(check, running) == ("ok", [])
    assert _eval(check, {**GOOD, "processes": {edr: False, "backup.exe": True}})[1] == [
        ("process", f"No está corriendo: {edr}")]
    assert _eval(check, {**GOOD, "processes": {edr: True}})[1] == [
        ("process", "Procesos: sin dato (backup.exe)")]
    assert _eval(check, GOOD)[1] == [("process", f"Procesos: sin dato ({edr}, backup.exe)")]
    # No processes for this platform: nothing to check.
    assert _eval(check, {"os": "linux"}) == ("ok", [])
    assert _eval(check, {"disk_encrypted": True})[1] == [("process", "Procesos: sin dato (sistema desconocido)")]


def test_new_requirements_need_a_fresh_report_too():
    check = PostureCheck(name="x", location={"action": "allow", "countries": ["AR"]})
    assert _eval(check, source=Source(AR_IP, "AR", None), at=NOW - timedelta(hours=25)) == ("unknown", [])


def test_global_requirements_are_unaffected():
    from app.models.server_config import ServerConfig
    cfg = ServerConfig(posture_firewall=False, posture_disk_encryption=False, posture_antivirus=False)
    assert posture_service.evaluate(cfg, GOOD, NOW, NOW) == ("ok", [])


def test_clean_validators():
    assert posture_service.clean_location({"action": "allow", "countries": ["ar", "UY", "AR"]}) == {
        "action": "allow", "countries": ["AR", "UY"]}
    assert posture_service.clean_location({"action": "deny", "countries": []}) is None
    for bad in ({"action": "maybe", "countries": ["AR"]}, {"action": "allow", "countries": ["ARG"]},
                {"action": "allow", "countries": ["A1"]}):
        with pytest.raises(ValueError):
            posture_service.clean_location(bad)
    assert posture_service.clean_network({"public": {"action": "allow", "cidrs": ["181.10.20.30/16", "8.8.8.8"]},
                                          "local": {"action": "deny", "cidrs": []}}) == {
        "public": {"action": "allow", "cidrs": ["181.10.0.0/16", "8.8.8.8/32"]}, "local": None}
    assert posture_service.clean_network({"public": None, "local": None}) is None
    with pytest.raises(ValueError):
        posture_service.clean_network({"public": {"action": "allow", "cidrs": ["10.0.0.0/33"]}})
    assert posture_service.clean_processes({"windows": [" agent.exe ", "agent.exe", ""], "linux": []}) == {
        "windows": ["agent.exe"]}
    for bad in ({"android": ["x"]}, {"windows": ["x" * 513]}, {"windows": [f"p{i}" for i in range(17)]}):
        with pytest.raises(ValueError):
            posture_service.clean_processes(bad)


def test_checks_needing_the_source_ip():
    assert posture_service.needs_source(PostureCheck(name="a", location={"action": "allow", "countries": ["AR"]}))
    assert posture_service.needs_source(PostureCheck(name="b", network={"public": {"action": "deny", "cidrs": ["1.0.0.0/8"]}}))
    assert not posture_service.needs_source(PostureCheck(name="c", network={"local": {"action": "deny", "cidrs": ["1.0.0.0/8"]}}))
    assert not posture_service.needs_source(PostureCheck(name="d", firewall=True))


# --- Task 3: public IP and re-evaluation ------------------------------------------------------

from types import SimpleNamespace  # noqa: E402

from app.models.group import GroupNetworkAccess, PeerGroup, PeerGroupMember  # noqa: E402
from app.models.network import Network  # noqa: E402
from app.models.peer import Peer  # noqa: E402
from app.models.server_config import ServerConfig  # noqa: E402
from app.services.policy_compiler import compile_access  # noqa: E402
from app.services.wg_service import PeerStatus  # noqa: E402

PLANTA = "192.168.207.0/24"


@pytest.fixture(autouse=True)
def no_wireguard(monkeypatch):
    from app.services import iptables_service, wg_service
    monkeypatch.setattr(wg_service, "apply_config", lambda *a, **k: None)
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: {})
    monkeypatch.setattr(iptables_service, "apply_iptables_rules", lambda *a, **k: None)


@pytest.fixture
def applied(monkeypatch):
    from app.services import sync_service
    calls = []
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda db: calls.append(1))
    return calls


@pytest.fixture
def lab(db, geoip):
    """Ana (good report) is in Soporte, which may reach Planta only from Argentina."""
    cfg = ServerConfig(private_key="s", public_key="spub", listen_port=51820, address="100.169.0.1/16",
                       endpoint="vpn.test", firewall_enabled=True)
    planta, soporte = Network(name="Planta", subnet=PLANTA), PeerGroup(name="Soporte")
    db.add_all([cfg, planta, soporte])
    db.commit()
    ana = Peer(name="ana", peer_type="roadwarrior", private_key="k", public_key="ka", assigned_ip="100.169.0.11/32",
               posture_report=json.dumps(GOOD, sort_keys=True), posture_reported_at=NOW)
    db.add(ana)
    db.commit()
    db.add(PeerGroupMember(peer_id=ana.id, group_id=soporte.id))
    argentina = PostureCheck(name="Argentina", location={"action": "allow", "countries": ["AR"]})
    cell = GroupNetworkAccess(group_id=soporte.id, network_id=planta.id, action="allow")
    cell.posture_checks.append(argentina)
    db.add_all([argentina, cell])
    db.commit()
    return SimpleNamespace(cfg=cfg, ana=ana, check=argentina, cell=cell)


def _status(key, endpoint, online=True):
    return {key: PeerStatus(public_key=key, endpoint=endpoint, last_handshake=1, rx_bytes=0, tx_bytes=0,
                            is_online=online)}


def test_note_public_ip_keeps_only_public_addresses():
    peer = Peer(name="x")
    assert posture_service.note_public_ip(peer, "192.168.1.5", "api", NOW) is False
    assert peer.public_ip is None
    assert posture_service.note_public_ip(peer, AR_IP, "api", NOW) is True
    assert (peer.public_ip, peer.public_ip_source) == (AR_IP, "api")
    assert posture_service.note_public_ip(peer, AR_IP, "api", NOW) is False


def test_wireguard_endpoint_wins_over_the_api_while_fresh():
    peer = Peer(name="x")
    assert posture_service.note_public_ip(peer, f"{AR_IP}:51820", "wireguard", NOW) is True
    # Dual stack: the API is reached over IPv6; it does not replace a fresh WireGuard endpoint.
    assert posture_service.note_public_ip(peer, AR6_IP, "api", NOW + timedelta(minutes=5)) is False
    assert peer.public_ip == AR_IP
    # The poller re-stamps an unchanged endpoint every 10 minutes.
    assert posture_service.note_public_ip(peer, f"{AR_IP}:51820", "wireguard", NOW + timedelta(minutes=11)) is False
    assert peer.public_ip_at == NOW + timedelta(minutes=11)
    # No WireGuard sighting for a while (relayed, offline): the API address counts.
    assert posture_service.note_public_ip(peer, UY_IP, "api", NOW + timedelta(minutes=30)) is True
    assert (peer.public_ip, peer.public_ip_source) == (UY_IP, "api")


def test_poller_stores_the_endpoint_and_reevaluates_only_on_change(db, lab, applied, monkeypatch):
    posture_service.refresh(db, now=NOW, apply=False)
    assert PLANTA not in compile_access(db, lab.ana.id).full  # public IP unknown yet
    calls = []
    real = posture_service.refresh
    monkeypatch.setattr(posture_service, "refresh", lambda db, peers=None, *a, **k: calls.append(peers) or real(db, peers, *a, **k))
    posture_service.track_sources(db, _status("ka", f"{AR_IP}:51820"), now=NOW)
    db.refresh(lab.ana)
    assert lab.ana.public_ip == AR_IP and lab.ana.public_ip_source == "wireguard"
    assert PLANTA in compile_access(db, lab.ana.id).full
    assert [[p.id for p in peers] for peers in calls] == [[lab.ana.id]]
    assert applied  # the location check flipped: permissions re-applied
    posture_service.track_sources(db, _status("ka", f"{AR_IP}:51820"), now=NOW + timedelta(minutes=1))
    assert len(calls) == 1  # same IP: nothing to evaluate
    posture_service.track_sources(db, _status("ka", f"{US_IP}:51820"), now=NOW + timedelta(minutes=2))
    assert len(calls) == 2
    assert PLANTA not in compile_access(db, lab.ana.id).full
    failures = posture_service.check_results(lab.ana)[str(lab.check.id)]["failures"]
    assert failures == [{"check": "location", "message": "Ubicación: sin dato (la IP 8.8.8.8 no figura en la base GeoIP)"}]


def test_poller_ignores_offline_and_relayed_peers(db, lab):
    posture_service.track_sources(db, _status("ka", f"{AR_IP}:51820", online=False), now=NOW)
    posture_service.track_sources(db, _status("ka", "127.0.0.1:40000"), now=NOW)
    db.refresh(lab.ana)
    assert lab.ana.public_ip is None


def test_no_reevaluation_when_no_check_needs_the_source(db, lab, monkeypatch):
    lab.check.location = None
    lab.check.firewall = True
    db.commit()
    geoip_service.reload_if_changed()
    calls = []
    monkeypatch.setattr(posture_service, "refresh", lambda *a, **k: calls.append(1))
    posture_service.track_sources(db, _status("ka", f"{AR_IP}:51820"), now=NOW)
    db.refresh(lab.ana)
    assert lab.ana.public_ip is None and calls == []  # nothing depends on it: not even tracked


def test_a_new_geoip_database_reevaluates_location_checks(db, lab, applied, geoip):
    lab.ana.public_ip, lab.ana.public_ip_source, lab.ana.public_ip_at = AR_IP, "wireguard", NOW
    db.commit()
    posture_service.track_sources(db, {}, now=NOW)  # first look at the database
    assert PLANTA in compile_access(db, lab.ana.id).full
    mmdb_writer.write(geoip, {AR_NET: "UY"}, build_epoch=1_765_929_600)
    os.utime(geoip, (1, 1))
    posture_service.track_sources(db, {}, now=NOW)
    assert PLANTA not in compile_access(db, lab.ana.id).full


@pytest.fixture
def app_from(db, monkeypatch):
    """A test client whose requests come from a given address: ``app_from(ip)``."""
    from contextlib import asynccontextmanager

    from fastapi.testclient import TestClient

    from app.database import get_db
    from app.main import app

    app.dependency_overrides[get_db] = lambda: db

    @asynccontextmanager
    async def test_lifespan(app):
        yield
    monkeypatch.setattr(app.router, "lifespan_context", test_lifespan)
    clients = []

    def make(ip):
        c = TestClient(app, client=(ip, 50000))
        clients.append(c)
        return c
    yield make
    app.dependency_overrides.clear()


def _login(c, db, lab):
    from app.models.user import User
    from app.services.auth_service import hash_password
    db.add(User(username="carla", password_hash=hash_password("secreta123"), must_change_password=False))
    db.commit()
    r = c.post("/api/v1/client/login", json={"username": "carla", "password": "secreta123"})
    assert r.status_code == 200, r.text
    peer = db.get(Peer, r.json()["device_id"])
    db.add(PeerGroupMember(peer_id=peer.id, group_id=lab.cell.group_id))
    db.commit()
    return peer, {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_heartbeat_records_the_api_ip_and_reevaluates(db, lab, app_from, applied):
    c = app_from(AR_IP)
    peer, headers = _login(c, db, lab)
    body = {"peer_id": peer.id, "tunnel_status": "connected", "posture": GOOD}
    assert c.post("/api/v1/client/status", json=body, headers=headers).status_code == 200
    db.refresh(peer)
    assert (peer.public_ip, peer.public_ip_source) == (AR_IP, "api")
    assert PLANTA in compile_access(db, peer.id).full
    # Same report, new address: re-evaluated even though the report did not change.
    c2 = app_from(US_IP)
    assert c2.post("/api/v1/client/status", json=body, headers=headers).status_code == 200
    db.refresh(peer)
    assert peer.public_ip == US_IP
    assert PLANTA not in compile_access(db, peer.id).full
    # Through the tunnel (an address of the VPN subnet 100.169.0.0/16, which is public space): ignored.
    c3 = app_from("100.169.0.40")
    assert c3.post("/api/v1/client/status", json=body, headers=headers).status_code == 200
    db.refresh(peer)
    assert peer.public_ip == US_IP


# --- Task 4: API ------------------------------------------------------------------------------

from app.models.user import User  # noqa: E402
from app.services.auth_service import create_access_token, hash_password  # noqa: E402


def _signed_in(client, db, name="root", **kw):
    user = User(username=name, password_hash=hash_password("secret123"), is_admin=True, must_change_password=False,
                role="admin", **kw)
    db.add(user)
    db.commit()
    client.cookies.set("netloom_token", create_access_token(user.id))
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"
    return user


@pytest.fixture
def admin(client, db, lab):
    return _signed_in(client, db, is_superadmin=True)


def test_crud_with_the_new_requirements(client, db, admin, applied):
    body = {"name": "Oficina", "location": {"action": "deny", "countries": ["us", "CN"]},
            "network": {"public": {"action": "allow", "cidrs": ["181.10.0.0/16"]},
                        "local": {"action": "deny", "cidrs": ["192.168.50.7/24"]}},
            "processes": {"windows": ["C:\\EDR\\agent.exe"], "linux": ["falcon-sensor"]}}
    r = client.post("/api/posture-checks", json=body)
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["location"] == {"action": "deny", "countries": ["US", "CN"]}
    assert out["network"] == {"public": {"action": "allow", "cidrs": ["181.10.0.0/16"]},
                              "local": {"action": "deny", "cidrs": ["192.168.50.0/24"]}}
    assert out["processes"] == {"windows": ["C:\\EDR\\agent.exe"], "linux": ["falcon-sensor"]}
    cid = out["id"]
    # PATCH: null removes a requirement; a missing field keeps it.
    r = client.patch(f"/api/posture-checks/{cid}", json={"location": None, "processes": {}})
    assert r.status_code == 200, r.text
    assert r.json()["location"] is None and r.json()["processes"] == {} and r.json()["network"] == out["network"]
    db.expire_all()
    check = db.get(PostureCheck, cid)
    assert check.location is None and check.processes is None
    from app.models.audit import AuditLog
    update = db.query(AuditLog).filter(AuditLog.action == "posture_check.update").one()
    assert "location" in json.loads(update.changes)


@pytest.mark.parametrize("bad", [
    {"location": {"action": "allow", "countries": ["ARG"]}},
    {"location": {"action": "maybe", "countries": ["AR"]}},
    {"network": {"public": {"action": "allow", "cidrs": ["999.1.1.1/8"]}}},
    {"processes": {"ios": ["x"]}},
])
def test_invalid_new_requirements_are_422(client, admin, bad):
    assert client.post("/api/posture-checks", json={"name": "x", **bad}).status_code == 422


def test_geoip_status_endpoint(client, db, lab, geoip):
    _signed_in(client, db, is_superadmin=True)
    st = client.get("/api/posture-checks/geoip").json()
    assert st == {"loaded": True, "path": str(geoip), "database_type": "GeoLite2-Country",
                  "build_date": "2025-12-16", "error": None}


def test_geoip_path_only_for_system_accounts(client, db, lab, geoip):
    from app.models.organization import Organization
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.commit()
    _signed_in(client, db, "jefa", org_id=2, is_superadmin=False)
    st = client.get("/api/posture-checks/geoip").json()
    assert st["loaded"] is True and st["path"] is None


def test_device_shows_public_ip_and_country(client, db, admin, lab):
    lab.ana.public_ip, lab.ana.public_ip_source, lab.ana.public_ip_at = AR_IP, "wireguard", NOW
    db.commit()
    body = client.get(f"/api/peers/{lab.ana.id}").json()
    assert body["posture_public_ip"] == AR_IP and body["posture_public_ip_source"] == "wireguard"
    assert body["posture_country"] == "AR" and body["posture_public_ip_at"].startswith(NOW.date().isoformat())


def test_report_carries_local_networks_and_processes(db, lab, app_from):
    c = app_from(AR_IP)
    peer, headers = _login(c, db, lab)
    posture = {**GOOD, "local_networks": ["192.168.1.23/24", "nonsense", "fe80::1/64"],
               "processes": {"C:\\EDR\\agent.exe": True}}
    r = c.post("/api/v1/client/status", json={"peer_id": peer.id, "tunnel_status": "connected", "posture": posture},
               headers=headers)
    assert r.status_code == 200, r.text
    db.refresh(peer)
    report = json.loads(peer.posture_report)
    assert report["local_networks"] == ["192.168.1.0/24", "fe80::/64"]
    assert report["processes"] == {"C:\\EDR\\agent.exe": True}
    # Too many processes, odd keys or values: the heartbeat is still accepted, the extra is dropped.
    too_many = {**GOOD, "processes": {**{f"p{i:03}": True for i in range(70)}, "x" * 600: True, "bad": "yes"}}
    r = c.post("/api/v1/client/status", json={"peer_id": peer.id, "tunnel_status": "connected", "posture": too_many},
               headers=headers)
    assert r.status_code == 200, r.text
    db.refresh(peer)
    assert len(json.loads(peer.posture_report)["processes"]) == 64


def test_config_tells_the_app_which_processes_to_look_for(db, lab, app_from):
    lab.check.processes = {"windows": ["C:\\EDR\\agent.exe"], "macos": ["EDRAgent"]}
    db.add(PostureCheck(name="Backup", processes={"windows": ["backup.exe", "C:\\EDR\\agent.exe"]}))
    db.commit()
    c = app_from(AR_IP)
    peer, headers = _login(c, db, lab)
    posture = c.get("/api/v1/client/config", headers=headers).json()["posture"]
    assert posture["processes"] == ["C:\\EDR\\agent.exe", "EDRAgent", "backup.exe"]  # platform unknown: all
    c.post("/api/v1/client/status", json={"peer_id": peer.id, "tunnel_status": "connected",
                                          "posture": {**GOOD, "os": "windows"}}, headers=headers)
    posture = c.get("/api/v1/client/config", headers=headers).json()["posture"]
    assert posture["processes"] == ["C:\\EDR\\agent.exe", "backup.exe"]


# --- Review fixes -----------------------------------------------------------------------------

def test_a_stale_public_ip_fails_location(db, lab, applied):
    lab.ana.public_ip, lab.ana.public_ip_source, lab.ana.public_ip_at = AR_IP, "wireguard", NOW
    db.commit()
    posture_service.refresh(db, now=NOW, apply=False)
    assert PLANTA in compile_access(db, lab.ana.id).full
    later = NOW + posture_service.public_ip_fresh() + timedelta(minutes=1)
    source = posture_service.source_of(lab.ana, later)
    assert source.reason == "stale" and source.country is None
    # The alert loop notices the IP went stale without any new event.
    lab.ana.posture_reported_at = later
    db.commit()
    posture_service.track_sources(db, {}, now=later)
    assert PLANTA not in compile_access(db, lab.ana.id).full
    failures = posture_service.check_results(lab.ana)[str(lab.check.id)]["failures"]
    assert failures[0]["message"].startswith("Ubicación: sin dato (la IP pública")


def test_stale_public_ip_fails_public_ranges():
    check = PostureCheck(name="x", network={"public": {"action": "deny", "cidrs": ["1.0.0.0/8"]}})
    assert _eval(check, source=Source(AR_IP, None, "stale"))[1] == [("network_public", "IP pública: sin dato (vieja)")]


def test_freshness_windows_follow_the_alert_interval(monkeypatch):
    monkeypatch.setattr(settings, "alert_interval", 60)
    assert posture_service.wg_restamp() == timedelta(minutes=5)
    assert posture_service.wg_fresh() == timedelta(minutes=15)
    assert posture_service.public_ip_fresh() == timedelta(minutes=30)
    monkeypatch.setattr(settings, "alert_interval", 300)
    assert posture_service.wg_fresh() == timedelta(minutes=75)
    assert posture_service.public_ip_fresh() == timedelta(minutes=150)


def test_api_keeps_the_ip_family_while_fresh():
    peer = Peer(name="x")
    assert posture_service.note_public_ip(peer, AR_IP, "api", NOW) is True
    # A dual-stack device whose API calls alternate v4/v6: the v6 address does not replace a fresh v4.
    assert posture_service.note_public_ip(peer, AR6_IP, "api", NOW + timedelta(minutes=1)) is False
    assert peer.public_ip == AR_IP
    # Same address again: re-stamped once the restamp window passed.
    assert posture_service.note_public_ip(peer, AR_IP, "api", NOW + timedelta(minutes=6)) is False
    assert peer.public_ip_at == NOW + timedelta(minutes=6)
    # Once the v4 address is stale, the v6 one counts.
    late = NOW + timedelta(minutes=7) + posture_service.public_ip_fresh()
    assert posture_service.note_public_ip(peer, AR6_IP, "api", late) is True
    # WireGuard may change family any time.
    assert posture_service.note_public_ip(peer, f"{UY_IP}:51820", "wireguard", late) is True


def test_relayed_device_gets_its_real_ip(db, lab):
    from app import nat
    lab.ana.user_id = None
    db.commit()
    from app.models.user import User
    u = User(username="ana", password_hash="x", must_change_password=False)
    db.add(u)
    db.commit()
    lab.ana.user_id = u.id
    db.commit()
    nat.relay_seen(db, u.id, lab.ana.id, (AR_IP, 40000), now=NOW)
    db.refresh(lab.ana)
    assert (lab.ana.public_ip, lab.ana.public_ip_source) == (AR_IP, "relay")
    # The heartbeat (which the user controls) does not override a fresh relay address.
    assert posture_service.note_public_ip(lab.ana, UY_IP, "api", NOW + timedelta(minutes=1)) is False
    # Without a peer id: the user's only device.
    nat.relay_seen(db, u.id, None, (UY_IP, 40000), now=NOW + timedelta(minutes=2))
    db.refresh(lab.ana)
    assert lab.ana.public_ip == UY_IP
    # The poller does not see relayed devices (127.0.0.1) and leaves the relay address alone.
    posture_service.track_sources(db, _status("ka", "127.0.0.1:40000"), now=NOW + timedelta(minutes=3))
    db.refresh(lab.ana)
    assert lab.ana.public_ip == UY_IP


def test_relay_reports_the_tcp_peer(monkeypatch):
    import asyncio

    from app import nat
    seen = []

    class Reader:
        def __init__(self):
            self.lines = [b"NLRELAY1 tok 5\n"]

        async def readline(self):
            return self.lines.pop(0)

        async def readexactly(self, n):
            raise asyncio.IncompleteReadError(b"", n)

    class Writer:
        def get_extra_info(self, name):
            return ("181.10.20.30", 40000) if name == "peername" else None

        def write(self, data):
            pass

        def close(self):
            pass

    asyncio.run(nat.handle_relay(Reader(), Writer(), ("127.0.0.1", 51820), lambda t: 7, lambda u, p: 51821,
                                 seen=lambda u, p, addr: seen.append((u, p, addr))))
    assert seen == [(7, 5, ("181.10.20.30", 40000))]


def test_local_networks_are_normalised_then_capped_and_tunnels_dropped(db, lab, app_from):
    c = app_from(AR_IP)
    peer, headers = _login(c, db, lab)
    many = [f"10.{i // 256}.{i % 256}.7/24" for i in range(40)] * 2  # duplicates first, 40 distinct
    posture = {**GOOD, "local_networks": ["100.169.0.11/16", "fd00::1/64", 7, *many]}
    r = c.post("/api/v1/client/status", json={"peer_id": peer.id, "tunnel_status": "connected", "posture": posture},
               headers=headers)
    assert r.status_code == 200, r.text
    db.refresh(peer)
    nets = json.loads(peer.posture_report)["local_networks"]
    assert len(nets) == 32 and "100.169.0.0/16" not in nets
    import ipaddress
    assert nets[:2] == ["10.0.0.0/24", "10.0.1.0/24"]
    assert nets == [str(n) for n in sorted(map(ipaddress.ip_network, nets), key=lambda n: (n.version, int(n.network_address)))]


def test_org_process_union_is_bounded(client, db, admin, applied):
    body = {"processes": {p: [f"{p}{i}" for i in range(16)] for p in ("windows", "macos", "linux")}}
    assert client.post("/api/posture-checks", json={"name": "a", **body}).status_code == 201  # 48
    r = client.post("/api/posture-checks", json={"name": "b", "processes": {"windows": [f"q{i}" for i in range(16)],
                                                                            "linux": ["z"]}})
    assert r.status_code == 422 and "64" in r.text
    assert client.post("/api/posture-checks", json={"name": "b", "processes": {"windows": [f"q{i}" for i in range(16)]}}).status_code == 201


def test_process_changes_reach_the_apps(db, lab, app_from, client, admin, applied):
    c = app_from(AR_IP)
    peer, headers = _login(c, db, lab)
    from app.services import client_events
    sent = []
    real = client_events.emit
    monkey = pytest.MonkeyPatch()
    monkey.setattr(client_events, "emit", lambda db_, type_, user_id, peer_id=None, **d: (sent.append((type_, peer_id)), real(db_, type_, user_id, peer_id, **d)))
    try:
        r = client.patch(f"/api/posture-checks/{lab.check.id}", json={"processes": {"windows": ["agent.exe"]}})
        assert r.status_code == 200
        assert (client_events.CONFIG_CHANGED, peer.id) in sent
        sent.clear()
        client.patch(f"/api/posture-checks/{lab.check.id}", json={"description": "x"})  # same processes
        assert sent == []
    finally:
        monkey.undo()
    r = c.post("/api/v1/client/status", json={"peer_id": peer.id, "tunnel_status": "connected",
                                              "posture": {**GOOD, "os": "windows"}}, headers=headers)
    assert r.json()["posture"] == {"processes": ["agent.exe"]}


def test_unknown_country_codes_are_refused():
    for bad in ("UK", "XX", "EU"):
        with pytest.raises(ValueError):
            posture_service.clean_location({"action": "allow", "countries": [bad]})
    assert posture_service.clean_location({"action": "allow", "countries": ["XK", "GB"]})["countries"] == ["XK", "GB"]


def test_geoip_error_is_redacted_for_org_admins(client, db, lab, tmp_path, monkeypatch):
    from app.models.organization import Organization
    path = tmp_path / "broken.mmdb"
    path.write_bytes(b"not a database")
    monkeypatch.setattr(settings, "geoip_db_path", str(path))
    geoip_service.reset()
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.commit()
    _signed_in(client, db, "jefa", org_id=2, is_superadmin=False)
    st = client.get("/api/posture-checks/geoip").json()
    assert st["loaded"] is False and st["path"] is None and st["error"] == "error"
    geoip_service.reset()


def test_in_place_overwrite_does_not_break_lookups(geoip):
    assert geoip_service.lookup(AR_IP) == ("AR", None)
    with open(geoip, "r+b") as fh:  # a careless copy over the live file
        fh.write(b"\x00" * 64)
    assert geoip_service.lookup(AR_IP) == ("AR", None)  # still the copy in memory
    mmdb_writer.write(geoip, {AR_NET: "UY"}, build_epoch=1_765_929_600)
    os.utime(geoip, (1, 1))
    assert geoip_service.reload_if_changed() is True
    assert geoip_service.lookup(AR_IP) == ("UY", None)


def test_any_process_rechecks_the_file_at_most_every_minute(geoip, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(geoip_service, "_monotonic", lambda: clock[0])
    geoip_service.reset()
    assert geoip_service.lookup(AR_IP) == ("AR", None)
    mmdb_writer.write(geoip, {AR_NET: "UY"}, build_epoch=1_765_929_600)
    os.utime(geoip, (1, 1))
    clock[0] += 30
    assert geoip_service.lookup(AR_IP) == ("AR", None)  # not yet
    clock[0] += 31
    assert geoip_service.lookup(AR_IP) == ("UY", None)
    assert geoip_service.status()["build_date"] == "2025-12-17"


def test_track_sources_does_nothing_without_source_checks(db, lab, monkeypatch):
    from app.services import wg_service
    lab.check.location = None
    lab.check.firewall = True
    db.commit()
    geoip_service.reload_if_changed()
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: pytest.fail("wg show called"))
    assert posture_service.track_sources(db) == []


def test_mmdb_writer_nested_prefixes(tmp_path, monkeypatch):
    path = tmp_path / "nested.mmdb"
    mmdb_writer.write(path, {"181.10.20.0/24": "UY", "181.0.0.0/8": "AR"})
    monkeypatch.setattr(settings, "geoip_db_path", str(path))
    geoip_service.reset()
    assert geoip_service.lookup("181.10.20.30") == ("UY", None)
    assert geoip_service.lookup("181.99.1.1") == ("AR", None)
    geoip_service.reset()
