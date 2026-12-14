"""Device posture: devices report their security state, the hub quarantines those that fail."""
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services import posture_service
from app.services.auth_service import create_access_token, hash_password

NOW = datetime(2026, 12, 14, 12, 0, 0)
GOOD = {"os": "windows", "os_version": "10.0.22631", "disk_encrypted": True,
        "antivirus_enabled": True, "antivirus_up_to_date": True, "firewall_enabled": True}


@pytest.fixture(autouse=True)
def no_wireguard(monkeypatch):
    from app.services import iptables_service, wg_service
    monkeypatch.setattr(wg_service, "apply_config", lambda *a, **k: None)
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: {})
    monkeypatch.setattr(iptables_service, "apply_iptables_rules", lambda *a, **k: None)


@pytest.fixture
def cfg(db):
    c = ServerConfig(private_key="k", public_key="p", listen_port=51820, address="100.169.0.1/16", endpoint="vpn")
    db.add(c)
    db.commit()
    return c


def _cfg(**kw):
    base = dict(posture_mode="warn", posture_disk_encryption=False, posture_antivirus=False,
                posture_firewall=False, posture_min_os=None)
    return SimpleNamespace(**{**base, **kw})


# --- Task 1: evaluation -----------------------------------------------------------------------

def test_defaults_after_migration(db, cfg):
    db.refresh(cfg)
    assert cfg.posture_mode == "warn" and not cfg.posture_disk_encryption
    assert not cfg.posture_antivirus and not cfg.posture_firewall and cfg.posture_min_os is None


def test_evaluate_ok_when_nothing_required():
    assert posture_service.evaluate(_cfg(), {"os": "windows"}, NOW, NOW) == ("ok", [])


def test_evaluate_lists_failures():
    c = _cfg(posture_disk_encryption=True, posture_antivirus=True, posture_firewall=True)
    status, failures = posture_service.evaluate(c, {**GOOD, "disk_encrypted": False, "antivirus_enabled": None}, NOW, NOW)
    assert status == "failing"
    assert [f["check"] for f in failures] == ["disk_encrypted", "antivirus"]
    assert "sin dato" in failures[1]["message"]


def test_antivirus_must_be_up_to_date():
    c = _cfg(posture_antivirus=True)
    status, failures = posture_service.evaluate(c, {**GOOD, "antivirus_up_to_date": False}, NOW, NOW)
    assert status == "failing" and failures[0]["check"] == "antivirus"


def test_min_os_compares_numerically():
    c = _cfg(posture_min_os=json.dumps({"windows": "10.0.19045"}))
    assert posture_service.evaluate(c, {**GOOD, "os_version": "10.0.9999"}, NOW, NOW)[0] == "failing"
    assert posture_service.evaluate(c, GOOD, NOW, NOW) == ("ok", [])
    assert posture_service.evaluate(c, {**GOOD, "os": "android", "os_version": "9"}, NOW, NOW) == ("ok", [])
    assert posture_service.evaluate(c, {**GOOD, "os_version": "Windows 11"}, NOW, NOW)[0] == "failing"
    assert posture_service.evaluate(c, {**GOOD, "os_version": None}, NOW, NOW)[0] == "failing"


def test_no_report_or_stale_is_unknown():
    assert posture_service.evaluate(_cfg(), None, None, NOW)[0] == "unknown"
    assert posture_service.evaluate(_cfg(), GOOD, NOW - timedelta(hours=25), NOW)[0] == "unknown"
    assert posture_service.evaluate(_cfg(), GOOD, NOW - timedelta(hours=23), NOW)[0] == "ok"


def test_quarantine_only_enforce_people_not_exempt():
    person = SimpleNamespace(peer_type="roadwarrior", posture_exempt=False, posture_status="failing")
    assert not posture_service.quarantined(_cfg(), person)
    enforce = _cfg(posture_mode="enforce")
    assert posture_service.quarantined(enforce, person)
    assert posture_service.quarantined(enforce, SimpleNamespace(**{**vars(person), "posture_status": None}))
    assert posture_service.quarantined(enforce, SimpleNamespace(**{**vars(person), "posture_status": "unknown"}))
    assert not posture_service.quarantined(enforce, SimpleNamespace(**{**vars(person), "posture_status": "ok"}))
    assert not posture_service.quarantined(enforce, SimpleNamespace(**{**vars(person), "posture_exempt": True}))
    assert not posture_service.quarantined(enforce, SimpleNamespace(**{**vars(person), "peer_type": "branch_office"}))
    assert not posture_service.quarantined(None, person)
