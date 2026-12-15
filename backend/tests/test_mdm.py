"""MDM/EDR integration (docs/superpowers/specs/2026-12-15-mdm-edr-design.md)."""
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from app.models.device_integration import DeviceComplianceRecord, DeviceIntegration
from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services import mdm_service, posture_service
from app.services.auth_service import create_access_token, hash_password
from app.utils import secret_box

NOW = datetime(2026, 12, 15, 12, 0, 0)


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


def _integration(db, provider="intune", name="Intune", **config):
    i = DeviceIntegration(provider=provider, name=name, enabled=True, config=json.dumps(config),
                          secret=secret_box.encrypt("s3cret", secret_box.MDM))
    db.add(i)
    db.commit()
    return i


def _record(db, integ, *, ext="d1", host=None, serial=None, compliant=True, detail="compliant", seen=NOW):
    r = DeviceComplianceRecord(integration_id=integ.id, external_id=ext, hostname=host,
                               host_norm=mdm_service.norm_host(host), serial=serial,
                               serial_norm=mdm_service.norm_serial(serial), compliant=compliant,
                               detail=detail, seen_at=seen)
    db.add(r)
    db.commit()
    return r


# --- matching keys ---------------------------------------------------------------------------

def test_hostname_is_compared_by_its_first_label_ignoring_case():
    assert mdm_service.norm_host("ana-nb.corp.local") == mdm_service.norm_host("ANA-NB") == "ana-nb"
    assert mdm_service.norm_host("  ") is None and mdm_service.norm_host(None) is None


def test_placeholder_serials_never_match():
    assert mdm_service.norm_serial(" pf3abc12 ") == "PF3ABC12"
    for junk in ("To be filled by O.E.M.", "Default string", "0", "System Serial Number", "None", "", "N/A"):
        assert mdm_service.norm_serial(junk) is None, junk


# --- providers -------------------------------------------------------------------------------

def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_intune_reads_every_page_with_an_app_token():
    seen = []

    def handler(req: httpx.Request):
        seen.append(str(req.url))
        if req.url.host == "login.microsoftonline.com":
            assert "/tenant-1/oauth2/v2.0/token" in req.url.path
            body = dict(x.split("=") for x in req.content.decode().split("&"))
            assert body["client_id"] == "app-1" and body["client_secret"] == "s3cret"
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        assert req.headers["authorization"] == "Bearer tok"
        if "skiptoken" not in str(req.url):
            return httpx.Response(200, json={
                "value": [{"id": "a", "deviceName": "ANA-NB", "serialNumber": "PF1", "complianceState": "compliant"}],
                "@odata.nextLink": "https://graph.microsoft.com/v1.0/deviceManagement/managedDevices?$skiptoken=2"})
        return httpx.Response(200, json={
            "value": [{"id": "b", "deviceName": "LUIS-PC", "serialNumber": "PF2", "complianceState": "noncompliant"}]})

    devices = mdm_service.fetch_intune({"tenant_id": "tenant-1", "client_id": "app-1"}, "s3cret", _client(handler))
    assert [(d.external_id, d.hostname, d.serial, d.compliant, d.detail) for d in devices] == [
        ("a", "ANA-NB", "PF1", True, "compliant"), ("b", "LUIS-PC", "PF2", False, "noncompliant")]


def test_crowdstrike_contained_hosts_are_not_compliant():
    def handler(req: httpx.Request):
        p = req.url.path
        if p == "/oauth2/token":
            return httpx.Response(201, json={"access_token": "cs", "expires_in": 1799})
        assert req.headers["authorization"] == "Bearer cs"
        if p == "/devices/queries/devices/v1":
            offset = int(req.url.params.get("offset", "0"))
            ids = ["h1", "h2"] if offset == 0 else []
            return httpx.Response(200, json={"resources": ids, "meta": {"pagination": {"total": 2, "offset": offset + len(ids)}}})
        if p == "/devices/entities/devices/v2":
            assert json.loads(req.content)["ids"] == ["h1", "h2"]
            return httpx.Response(200, json={"resources": [
                {"device_id": "h1", "hostname": "ana-nb", "serial_number": "PF1", "status": "normal"},
                {"device_id": "h2", "hostname": "luis-pc", "serial_number": "PF2", "status": "contained"}]})
        raise AssertionError(p)

    devices = mdm_service.fetch_crowdstrike({"base_url": "https://api.us-2.crowdstrike.com"}, "s3cret",
                                            _client(handler), client_id="cid")
    assert [(d.hostname, d.compliant, d.detail) for d in devices] == [("ana-nb", True, "normal"), ("luis-pc", False, "contained")]


def test_sentinelone_infected_or_isolated_agents_are_not_compliant():
    def handler(req: httpx.Request):
        assert req.headers["authorization"] == "ApiToken s3cret"
        assert req.url.path == "/web/api/v2.1/agents"
        if not req.url.params.get("cursor"):
            return httpx.Response(200, json={"data": [
                {"id": "1", "computerName": "ANA-NB", "serialNumber": "PF1", "isActive": True, "infected": False,
                 "networkStatus": "connected"},
                {"id": "2", "computerName": "LUIS-PC", "serialNumber": "PF2", "isActive": True, "infected": True,
                 "networkStatus": "connected"}], "pagination": {"nextCursor": "c2"}})
        return httpx.Response(200, json={"data": [
            {"id": "3", "computerName": "EVA-PC", "serialNumber": "PF3", "isActive": True, "infected": False,
             "networkStatus": "disconnected"}], "pagination": {"nextCursor": None}})

    devices = mdm_service.fetch_sentinelone({"base_url": "https://acme.sentinelone.net"}, "s3cret", _client(handler))
    assert [(d.hostname, d.compliant) for d in devices] == [("ANA-NB", True), ("LUIS-PC", False), ("EVA-PC", False)]
    assert "infected" in devices[1].detail and "isolated" in devices[2].detail


# --- sync -------------------------------------------------------------------------------------

def _dev(ext, host, serial, ok=True):
    return mdm_service.Device(external_id=ext, hostname=host, serial=serial, compliant=ok, detail="x")


def test_sync_replaces_the_snapshot(db, cfg):
    integ = _integration(db, tenant_id="t", client_id="c")
    mdm_service.sync(db, integ, fetch=lambda i: [_dev("a", "ANA-NB", "PF1"), _dev("b", "LUIS", "PF2")], now=NOW)
    mdm_service.sync(db, integ, fetch=lambda i: [_dev("a", "ANA-NB", "PF1", ok=False)], now=NOW + timedelta(minutes=15))
    rows = db.query(DeviceComplianceRecord).all()
    assert [(r.external_id, r.compliant) for r in rows] == [("a", False)]
    db.refresh(integ)
    assert integ.last_sync_at == NOW + timedelta(minutes=15) and integ.last_error is None and integ.device_count == 1


def test_a_failed_sync_keeps_the_last_snapshot(db, cfg):
    integ = _integration(db)
    mdm_service.sync(db, integ, fetch=lambda i: [_dev("a", "ANA-NB", "PF1")], now=NOW)

    def boom(i):
        raise httpx.ConnectError("no route")
    mdm_service.sync(db, integ, fetch=boom, now=NOW + timedelta(minutes=15))
    db.refresh(integ)
    assert db.query(DeviceComplianceRecord).count() == 1
    assert "no route" in integ.last_error and integ.last_sync_at == NOW


def test_sync_error_never_leaks_the_secret(db, cfg):
    integ = _integration(db)

    def boom(i):
        raise RuntimeError("bad credentials s3cret")
    mdm_service.sync(db, integ, fetch=boom, now=NOW)
    db.refresh(integ)
    assert "s3cret" not in integ.last_error


def test_run_if_due_syncs_pull_integrations_every_15_minutes(db, cfg):
    integ = _integration(db)
    _integration(db, provider="webhook", name="Jamf")
    calls = []
    fetch = lambda i: calls.append(i.provider) or []  # noqa: E731
    mdm_service.run_if_due(db, now=NOW, fetch=fetch)
    mdm_service.run_if_due(db, now=NOW + timedelta(minutes=5), fetch=fetch)
    mdm_service.run_if_due(db, now=NOW + timedelta(minutes=16), fetch=fetch)
    assert calls == ["intune", "intune"]
    integ.enabled = False
    db.commit()
    mdm_service.run_if_due(db, now=NOW + timedelta(hours=1), fetch=fetch)
    assert calls == ["intune", "intune"]


# --- verdicts and posture ---------------------------------------------------------------------

def test_serial_wins_over_hostname(db, cfg):
    integ = _integration(db)
    _record(db, integ, ext="a", host="ANA-NB", serial="OTHER", compliant=False)
    _record(db, integ, ext="b", host="X", serial="PF1", compliant=True)
    v = mdm_service.verdicts(db, {"hostname": "ana-nb", "serial_number": "pf1"}, NOW)
    assert [(x["integration"], x["compliant"]) for x in v] == [("Intune", True)]


def test_hostname_is_used_when_the_serial_is_unknown(db, cfg):
    integ = _integration(db)
    _record(db, integ, host="ANA-NB.corp.local", serial=None, compliant=True)
    assert mdm_service.verdicts(db, {"hostname": "ana-nb", "serial_number": "To be filled by O.E.M."}, NOW)[0]["compliant"]


def test_stale_and_disabled_integrations_are_ignored(db, cfg):
    old = _integration(db, provider="webhook", name="Jamf")
    _record(db, old, host="ANA-NB", seen=NOW - timedelta(days=8))
    off = _integration(db, name="Viejo")
    _record(db, off, host="ANA-NB")
    off.enabled = False
    db.commit()
    assert mdm_service.verdicts(db, {"hostname": "ana-nb"}, NOW) == []


def _pcfg(**kw):
    base = dict(posture_mode="warn", posture_disk_encryption=False, posture_antivirus=False,
                posture_firewall=False, posture_min_os=None, posture_managed=True)
    return SimpleNamespace(**{**base, **kw})


def test_managed_requirement_passes_with_one_compliant_verdict():
    managed = [{"integration": "Intune", "compliant": False, "detail": "noncompliant"},
               {"integration": "CrowdStrike", "compliant": True, "detail": "normal"}]
    assert posture_service.evaluate(_pcfg(), {"hostname": "a"}, NOW, NOW, managed=managed) == ("ok", [])


def test_managed_requirement_failures():
    rep = {"hostname": "a"}
    st, f = posture_service.evaluate(_pcfg(), rep, NOW, NOW, managed=[])
    assert st == "failing" and f == [{"check": "managed", "message": "No figura en ningún MDM/EDR"}]
    st, f = posture_service.evaluate(_pcfg(), rep, NOW, NOW,
                                     managed=[{"integration": "Intune", "compliant": False, "detail": "noncompliant"}])
    assert f[0]["message"] == "Intune: no cumple (noncompliant)"
    st, f = posture_service.evaluate(_pcfg(), {"os": "windows"}, NOW, NOW, managed=[])
    assert f[0]["message"] == "Sin nombre ni número de serie para buscarlo en el MDM/EDR"


def test_requirement_off_ignores_mdm():
    assert posture_service.evaluate(_pcfg(posture_managed=False), {"os": "windows"}, NOW, NOW, managed=[]) == ("ok", [])


@pytest.fixture
def ana(db, cfg):
    u = User(username="ana", password_hash=hash_password("x"), is_active=True)
    db.add(u)
    db.commit()
    p = Peer(name="ana-nb", public_key="ka", private_key="pk", assigned_ip="100.169.0.10/32", peer_type="roadwarrior", user_id=u.id)
    db.add(p)
    db.commit()
    return SimpleNamespace(user=u, peer=p, headers={"Authorization": f"Bearer {create_access_token(u.id, 'netloom-client')}"})


def test_heartbeat_report_carries_hostname_and_serial(client, db, ana):
    ana_cfg = db.query(ServerConfig).first()
    ana_cfg.posture_managed = True
    db.commit()
    integ = _integration(db)
    _record(db, integ, host="ANA-NB", serial="PF1", compliant=True, seen=datetime.utcnow())
    r = client.post("/api/v1/client/status", headers=ana.headers, json={
        "peer_id": ana.peer.id, "tunnel_status": "connected",
        "posture": {"os": "windows", "hostname": "ANA-NB", "serial_number": "PF1"}})
    assert r.status_code == 200
    db.refresh(ana.peer)
    assert ana.peer.posture_status == "ok"


def test_heartbeat_rejects_huge_identity(client, db, ana):
    r = client.post("/api/v1/client/status", headers=ana.headers, json={
        "peer_id": ana.peer.id, "tunnel_status": "connected", "posture": {"hostname": "x" * 300}})
    assert r.status_code == 422


def test_a_sync_that_changes_a_verdict_reevaluates_posture(db, ana):
    c = db.query(ServerConfig).first()
    c.posture_managed = True
    ana.peer.posture_report = json.dumps({"hostname": "ANA-NB"})
    ana.peer.posture_reported_at = NOW
    db.commit()
    integ = _integration(db)
    mdm_service.sync(db, integ, fetch=lambda i: [_dev("a", "ANA-NB", None, ok=True)], now=NOW)
    db.refresh(ana.peer)
    assert ana.peer.posture_status == "ok"
    mdm_service.sync(db, integ, fetch=lambda i: [_dev("a", "ANA-NB", None, ok=False)], now=NOW + timedelta(minutes=15))
    db.refresh(ana.peer)
    assert ana.peer.posture_status == "failing"


# --- push (webhook) ---------------------------------------------------------------------------

@pytest.fixture
def auth_headers(client, db):
    from tests.test_overlays import _as, _user
    _as(client, _user(db, "root"))  # superadmin (conftest default)
    return {}


def test_push_with_its_token_upserts_devices(client, db, cfg):
    integ, token = mdm_service.create_webhook(db, "Jamf")
    h = {"Authorization": f"Bearer {token}"}
    r = client.post("/api/v1/device-compliance", headers=h, json={"devices": [
        {"id": "m1", "hostname": "ANA-MAC", "serial_number": "C02X", "compliant": True, "detail": "managed"}]})
    assert r.status_code == 200 and r.json() == {"received": 1}
    r = client.post("/api/v1/device-compliance", headers=h, json={"devices": [
        {"id": "m1", "hostname": "ANA-MAC", "serial_number": "C02X", "compliant": False}]})
    rows = db.query(DeviceComplianceRecord).all()
    assert [(x.external_id, x.compliant) for x in rows] == [("m1", False)]


def test_push_needs_the_right_token(client, db, cfg):
    mdm_service.create_webhook(db, "Jamf")
    assert client.post("/api/v1/device-compliance", headers={"Authorization": "Bearer nope"},
                       json={"devices": []}).status_code == 401
    assert client.post("/api/v1/device-compliance", json={"devices": []}).status_code == 401


def test_push_is_bounded(client, db, cfg):
    _, token = mdm_service.create_webhook(db, "Jamf")
    many = [{"id": str(i), "hostname": "h", "compliant": True} for i in range(1001)]
    assert client.post("/api/v1/device-compliance", headers={"Authorization": f"Bearer {token}"},
                       json={"devices": many}).status_code == 422


def test_a_disabled_webhook_rejects_posts(client, db, cfg):
    integ, token = mdm_service.create_webhook(db, "Jamf")
    integ.enabled = False
    db.commit()
    assert client.post("/api/v1/device-compliance", headers={"Authorization": f"Bearer {token}"},
                       json={"devices": []}).status_code == 401


# --- admin API --------------------------------------------------------------------------------

def test_api_creates_lists_and_hides_secrets(client, auth_headers, db, cfg):
    r = client.post("/api/system/device-integrations", headers=auth_headers, json={
        "provider": "intune", "name": "Intune", "config": {"tenant_id": "t", "client_id": "c"}, "secret": "s3cret"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert "secret" not in body and body["has_secret"] is True and body["config"] == {"tenant_id": "t", "client_id": "c"}
    listed = client.get("/api/system/device-integrations", headers=auth_headers).json()
    assert "s3cret" not in json.dumps(listed)
    assert secret_box.decrypt(db.query(DeviceIntegration).one().secret, secret_box.MDM) == "s3cret"


def test_api_validates_provider_config(client, auth_headers, cfg):
    bad = client.post("/api/system/device-integrations", headers=auth_headers, json={
        "provider": "intune", "name": "x", "config": {"tenant_id": "t"}, "secret": "s"})
    assert bad.status_code == 422
    bad = client.post("/api/system/device-integrations", headers=auth_headers, json={
        "provider": "crowdstrike", "name": "x", "config": {"client_id": "c", "base_url": "http://evil"}, "secret": "s"})
    assert bad.status_code == 422  # only https
    bad = client.post("/api/system/device-integrations", headers=auth_headers, json={
        "provider": "other", "name": "x", "config": {}, "secret": "s"})
    assert bad.status_code == 422


def test_api_webhook_returns_its_token_once(client, auth_headers, db, cfg):
    r = client.post("/api/system/device-integrations", headers=auth_headers,
                    json={"provider": "webhook", "name": "Jamf", "config": {}})
    assert r.status_code == 201 and r.json()["token"].startswith("nlc_")
    iid = r.json()["id"]
    assert "token" not in client.get("/api/system/device-integrations", headers=auth_headers).json()[0]
    rotated = client.post(f"/api/system/device-integrations/{iid}/token", headers=auth_headers).json()["token"]
    assert rotated != r.json()["token"]
    assert client.post("/api/v1/device-compliance", headers={"Authorization": f"Bearer {r.json()['token']}"},
                       json={"devices": []}).status_code == 401


def test_api_update_keeps_the_secret_unless_given(client, auth_headers, db, cfg):
    iid = client.post("/api/system/device-integrations", headers=auth_headers, json={
        "provider": "sentinelone", "name": "S1", "config": {"base_url": "https://acme.sentinelone.net"},
        "secret": "s3cret"}).json()["id"]
    r = client.put(f"/api/system/device-integrations/{iid}", headers=auth_headers, json={"name": "S1 prod", "enabled": False})
    assert r.status_code == 200 and r.json()["name"] == "S1 prod" and not r.json()["enabled"]
    assert secret_box.decrypt(db.query(DeviceIntegration).one().secret, secret_box.MDM) == "s3cret"


def test_api_sync_now_and_delete(client, auth_headers, db, cfg, monkeypatch):
    iid = client.post("/api/system/device-integrations", headers=auth_headers, json={
        "provider": "sentinelone", "name": "S1", "config": {"base_url": "https://acme.sentinelone.net"},
        "secret": "s3cret"}).json()["id"]
    monkeypatch.setitem(mdm_service.FETCHERS, "sentinelone", lambda cfg, secret, client, **kw: [_dev("1", "ANA", "PF1")])
    r = client.post(f"/api/system/device-integrations/{iid}/sync", headers=auth_headers)
    assert r.status_code == 200 and r.json()["device_count"] == 1 and r.json()["last_error"] is None
    assert client.delete(f"/api/system/device-integrations/{iid}", headers=auth_headers).status_code == 204
    assert db.query(DeviceComplianceRecord).count() == 0


def test_api_is_superadmin_only(client, db, cfg):
    from app.models.organization import Organization
    from tests.test_flow_logs import _org_admin
    from tests.test_overlays import _as
    db.add(Organization(id=2, name="Acme", slug="acme"))
    db.flush()
    _as(client, _org_admin(db, "orgadmin", 2))
    assert client.get("/api/system/device-integrations").status_code == 403


def test_posture_settings_carry_the_managed_requirement(client, auth_headers, db, cfg):
    r = client.put("/api/system/posture", headers=auth_headers, json={"managed": True})
    assert r.status_code == 200 and r.json()["managed"] is True
    db.refresh(cfg)
    assert cfg.posture_managed


def test_device_detail_lists_mdm_verdicts(client, auth_headers, db, ana):
    integ = _integration(db)
    _record(db, integ, host="ANA-NB", compliant=True, seen=datetime.utcnow())
    ana.peer.posture_report = json.dumps({"hostname": "ana-nb"})
    db.commit()
    row = next(p for p in client.get("/api/peers", headers=auth_headers).json() if p["id"] == ana.peer.id)
    assert [(v["integration"], v["compliant"]) for v in row["posture_mdm"]] == [("Intune", True)]
