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
