"""Event export API: /api/system/event-export (docs/SIEM.md). No real traffic."""
import json

import pytest

from app.models.audit import AuditLog
from app.models.event_export import EventExportDestination, EventExportOutbox
from app.models.organization import Organization
from app.services import event_export_service as svc
from app.services import event_export_transport as tr
from app.utils import secret_box

BASE = "/api/system/event-export/destinations"

WEBHOOK = {"name": "Datadog", "kind": "webhook",
           "config": {"url": "https://http-intake.logs.datadoghq.com/api/v2/logs", "header_name": "DD-API-KEY",
                      "format": "json"},
           "header_value": "dd-key-123", "hmac_secret": "hmac-456",
           "action_prefixes": ["device.", "auth."]}
SYSLOG = {"name": "Splunk", "kind": "syslog",
          "config": {"host": "10.0.0.20", "port": 6514, "transport": "tls", "format": "cef"}}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(tr, "_resolve", lambda host, port: ["203.0.113.10"])

    def forbidden(*a, **k):
        raise AssertionError("real network")

    monkeypatch.setattr(tr, "_http_client", forbidden)
    monkeypatch.setattr(tr, "_udp_send", forbidden)
    monkeypatch.setattr(tr, "_tcp_send", forbidden)


@pytest.fixture
def root(client, db):
    from tests.test_overlays import _as, _user
    u = _user(db, "root")
    _as(client, u)
    return u


def _audits(db, action):
    return [json.loads(a.details or "{}") for a in db.query(AuditLog).filter(AuditLog.action == action).order_by(AuditLog.id).all()]


def test_create_list_and_never_return_secrets(client, db, root):
    r = client.post(BASE, json=WEBHOOK)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["has_header_value"] is True and body["has_hmac_secret"] is True
    assert "header_value" not in body and "hmac_secret" not in body
    assert body["config"]["header_name"] == "DD-API-KEY"
    assert body["action_prefixes"] == ["device.", "auth."] and body["org_ids"] is None
    assert body["connection_events"] is False and body["enabled"] is True
    assert body["status"] == {"last_success_at": None, "last_error": None, "last_error_at": None,
                              "queued": 0, "failed": 0, "dropped": 0}
    dest = db.get(EventExportDestination, body["id"])
    assert dest.header_value != "dd-key-123"
    assert secret_box.decrypt(dest.header_value, secret_box.SIEM) == "dd-key-123"
    assert secret_box.decrypt(dest.hmac_secret, secret_box.SIEM) == "hmac-456"
    listed = client.get(BASE).json()
    assert [d["name"] for d in listed] == ["Datadog"]
    assert "dd-key-123" not in json.dumps(listed) and "hmac-456" not in json.dumps(listed)
    r = client.post(BASE, json=SYSLOG)
    assert r.status_code == 201, r.text
    assert r.json()["config"] == {"host": "10.0.0.20", "port": 6514, "transport": "tls", "format": "cef",
                                  "facility": 13, "ca_pem": None}


def test_audit_of_config_changes_has_no_secrets(client, db, root):
    url = "https://siem.example.com/hooks/PATHTOKEN/in?api_key=QUERYKEY"
    did = client.post(BASE, json=WEBHOOK | {"config": WEBHOOK["config"] | {"url": url}}).json()["id"]
    client.put(f"{BASE}/{did}", json={"header_value": "new-key", "hmac_secret": "", "name": "DD"})
    client.delete(f"{BASE}/{did}")
    everything = json.dumps([a.details for a in db.query(AuditLog).all()])
    for secret in ("dd-key-123", "hmac-456", "new-key", "QUERYKEY", "PATHTOKEN"):
        assert secret not in everything
    [created] = _audits(db, "siem.destination_created")
    assert created["header_value"] == "set" and created["config"]["url"] == "https://siem.example.com"
    [updated] = _audits(db, "siem.destination_updated")
    assert updated == {"name": "DD", "header_value": "changed", "hmac_secret": "cleared"}
    assert _audits(db, "siem.destination_deleted") == [{"name": "DD", "kind": "webhook"}]


@pytest.mark.parametrize("config,msg", [
    ({"url": "http://siem.example.com/"}, "https"),
    ({"url": "https://user:pw@siem.example.com/"}, "usuario"),
    ({"url": "https://127.0.0.1/"}, "no permitida"),
    ({"url": "https://169.254.169.254/latest"}, "no permitida"),
    ({"url": "https://localhost/"}, "no permitida"),
    ({"url": "https:///nohost"}, "https"),
    ({"url": "https://siem.example.com/", "header_name": "Host"}, "encabezado"),
    ({"url": "https://siem.example.com/", "header_name": "Bad Header"}, "encabezado"),
    ({"url": "https://siem.example.com/", "format": "xml"}, ""),
])
def test_webhook_validation(client, root, config, msg):
    r = client.post(BASE, json={"name": "x", "kind": "webhook", "config": config})
    assert r.status_code == 422, r.text
    assert msg in json.dumps(r.json(), ensure_ascii=False)


def test_header_value_needs_a_header_name_and_no_newlines(client, root):
    cfg = {"url": "https://siem.example.com/"}
    assert client.post(BASE, json={"name": "x", "kind": "webhook", "config": cfg,
                                   "header_value": "k"}).status_code == 422
    assert client.post(BASE, json={"name": "x", "kind": "webhook", "config": cfg | {"header_name": "Authorization"},
                                   "header_value": "Bearer a\r\nX-Evil: 1"}).status_code == 422


@pytest.mark.parametrize("config", [
    {"host": "127.0.0.1", "port": 514, "transport": "udp", "format": "json"},
    {"host": "syslog.example.com", "port": 0, "transport": "udp", "format": "json"},
    {"host": "syslog.example.com", "port": 514, "transport": "smoke", "format": "json"},
    {"host": "syslog.example.com", "port": 514, "transport": "udp", "format": "leef"},
    {"host": "syslog.example.com", "port": 514, "transport": "udp", "format": "json", "facility": 24},
    {"host": "bad host", "port": 514, "transport": "udp", "format": "json"},
    {"host": "syslog.example.com", "port": 514, "transport": "tls", "format": "json", "ca_pem": "nope"},
])
def test_syslog_validation(client, root, config):
    assert client.post(BASE, json={"name": "x", "kind": "syslog", "config": config}).status_code == 422


def test_filters_are_validated(client, db, root):
    db.add(Organization(id=2, name="Acme", slug="acme"))
    db.commit()
    ok = client.post(BASE, json=SYSLOG | {"org_ids": [2, 1, 2], "action_prefixes": ["device.", " auth. ", ""]})
    assert ok.status_code == 201, ok.text
    assert ok.json()["org_ids"] == [1, 2] and ok.json()["action_prefixes"] == ["device.", "auth."]
    assert client.post(BASE, json=SYSLOG | {"org_ids": [99]}).status_code == 422
    assert client.post(BASE, json=SYSLOG | {"action_prefixes": ["dev ice"]}).status_code == 422
    # null means every organization; an empty list is a mistake, not "all".
    r = client.post(BASE, json=SYSLOG | {"org_ids": []})
    assert r.status_code == 422 and "al menos una organización" in r.text
    did = ok.json()["id"]
    assert client.put(f"{BASE}/{did}", json={"org_ids": []}).status_code == 422
    allr = client.post(BASE, json=SYSLOG | {"org_ids": None, "action_prefixes": []}).json()
    assert allr["org_ids"] is None and allr["action_prefixes"] is None


def test_update_keeps_secrets_unless_given_and_url_host_change_needs_them_again(client, db, root):
    did = client.post(BASE, json=WEBHOOK).json()["id"]
    r = client.put(f"{BASE}/{did}", json={"enabled": False, "connection_events": True, "org_ids": [1]})
    assert r.status_code == 200 and r.json()["enabled"] is False and r.json()["connection_events"] is True
    assert r.json()["has_header_value"] is True
    same_host = WEBHOOK["config"] | {"url": "https://http-intake.logs.datadoghq.com/other"}
    assert client.put(f"{BASE}/{did}", json={"config": same_host}).status_code == 200
    other_host = WEBHOOK["config"] | {"url": "https://evil.example.com/"}
    r = client.put(f"{BASE}/{did}", json={"config": other_host})
    assert r.status_code == 422 and "encabezado" in r.json()["detail"]
    r = client.put(f"{BASE}/{did}", json={"config": other_host, "header_value": "fresh"})
    assert r.status_code == 200
    dest = db.get(EventExportDestination, did)
    db.refresh(dest)
    assert secret_box.decrypt(dest.header_value, secret_box.SIEM) == "fresh"
    r = client.put(f"{BASE}/{did}", json={"header_value": "", "hmac_secret": ""})
    assert r.json()["has_header_value"] is False and r.json()["has_hmac_secret"] is False


def test_kind_cannot_change_and_unknown_is_404(client, root):
    did = client.post(BASE, json=SYSLOG).json()["id"]
    assert client.put(f"{BASE}/{did}", json={"config": WEBHOOK["config"]}).status_code == 422
    assert client.put(f"{BASE}/999", json={"name": "x"}).status_code == 404
    assert client.delete(f"{BASE}/999").status_code == 404
    assert client.get(f"{BASE}/999/status").status_code == 404
    assert client.post(f"{BASE}/999/test").status_code == 404


def test_delete_removes_queue(client, db, root):
    did = client.post(BASE, json=SYSLOG).json()["id"]
    client.put(f"{BASE}/{did}", json={"name": "Splunk 2"})  # audited → queued for this destination
    assert db.query(EventExportOutbox).filter(EventExportOutbox.destination_id == did).count() >= 1
    assert client.delete(f"{BASE}/{did}").status_code == 204
    assert db.query(EventExportOutbox).count() == 0
    assert db.get(EventExportDestination, did) is None


def test_test_endpoint_sends_now_and_leaves_the_delivery_state_alone(client, db, root, monkeypatch):
    sent = []
    did = client.post(BASE, json=WEBHOOK).json()["id"]
    dest = db.get(EventExportDestination, did)
    dest.last_error = "HTTP 503"
    db.commit()

    def fake_send(dest, events):
        sent.append(events)
        if len(sent) == 2:
            raise tr.DeliveryError("HTTP 403")
        return [None] * len(events)

    monkeypatch.setattr(svc, "send", fake_send)
    r = client.post(f"{BASE}/{did}/test")
    assert r.status_code == 200 and r.json() == {"ok": True, "error": None}
    [[event]] = sent
    assert event["action"] == "siem.test" and event["version"] == 1 and event["actor"]["username"] == "root"
    # A good test doesn't hide that the queue is failing.
    st = client.get(f"{BASE}/{did}/status").json()
    assert st["last_success_at"] is None and st["last_error"] == "HTTP 503"
    r = client.post(f"{BASE}/{did}/test")
    assert r.json() == {"ok": False, "error": "HTTP 403"}
    st = client.get(f"{BASE}/{did}/status").json()
    assert st["last_error"] == "HTTP 503"
    assert [a["ok"] for a in _audits(db, "siem.destination_tested")] == [True, False]


def test_status_counts(client, db, root):
    did = client.post(BASE, json=SYSLOG | {"action_prefixes": ["device."]}).json()["id"]
    from datetime import datetime
    now = datetime.utcnow()
    for status in ("pending", "pending", "failed", "delivered"):
        db.add(EventExportOutbox(destination_id=did, event="{}", status=status, attempts=0,
                                 next_attempt_at=now, created_at=now))
    dest = db.get(EventExportDestination, did)
    dest.dropped_count = 7
    db.commit()
    st = client.get(f"{BASE}/{did}/status").json()
    assert (st["queued"], st["failed"], st["dropped"]) == (2, 1, 7)


def test_superadmin_only(client, db):
    from tests.test_flow_logs import _org_admin
    from tests.test_overlays import _as
    db.add(Organization(id=2, name="Acme", slug="acme"))
    db.flush()
    _as(client, _org_admin(db, "orgadmin", 2))
    assert client.get(BASE).status_code == 403
    assert client.post(BASE, json=SYSLOG).status_code == 403


def test_url_is_masked_and_write_only(client, db, root):
    url = "https://hooks.example.com:8443/services/T0KEN123?sig=abc"
    r = client.post(BASE, json=WEBHOOK | {"config": {"url": url, "format": "json"}, "header_value": None})
    assert r.status_code == 201, r.text
    did = r.json()["id"]
    assert r.json()["config"]["url"] == "https://hooks.example.com:8443/…"
    assert "T0KEN123" not in client.get(BASE).text
    # Omitted, empty or sent back masked: the stored URL stays.
    for cfg in ({"format": "ndjson"}, {"url": "", "format": "ndjson"},
                {"url": "https://hooks.example.com:8443/…", "format": "ndjson"}):
        assert client.put(f"{BASE}/{did}", json={"config": cfg}).status_code == 200
        db.expire_all()
        stored = json.loads(db.get(EventExportDestination, did).config)
        assert stored["url"] == url and stored["format"] == "ndjson"
    # A new URL replaces it.
    assert client.put(f"{BASE}/{did}", json={"config": {"url": "https://hooks.example.com:8443/new"}}).status_code == 200
    db.expire_all()
    assert json.loads(db.get(EventExportDestination, did).config)["url"] == "https://hooks.example.com:8443/new"
    # A bare origin is shown as is.
    r = client.post(BASE, json={"name": "b", "kind": "webhook", "config": {"url": "https://siem.example.com/"}})
    assert r.json()["config"]["url"] == "https://siem.example.com"


def test_omitted_url_still_needs_the_header_when_nothing_changes_host(client, db, root):
    did = client.post(BASE, json=WEBHOOK).json()["id"]
    # Keeping the URL (omitted) keeps the host: the header value may stay.
    assert client.put(f"{BASE}/{did}", json={"config": {"header_name": "DD-API-KEY"}}).status_code == 200


def test_audit_entries_land_where_other_system_settings_do(client, db, root):
    """No organization owns a destination: like SMTP, SSO or MDM settings, the entry goes to the
    acting superadmin's organization (not looked up through the target)."""
    did = client.post(BASE, json=SYSLOG).json()["id"]
    entry = db.query(AuditLog).filter(AuditLog.action == "siem.destination_created").one()
    assert entry.target_type == "event_export_destination" and entry.target_id == did
    assert entry.org_id == root.org_id
