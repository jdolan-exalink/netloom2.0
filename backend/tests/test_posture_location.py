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
