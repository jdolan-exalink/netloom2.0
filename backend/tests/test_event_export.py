"""Event export to SIEMs (docs/superpowers/specs/2026-12-16-exportar-eventos-design.md).

No real traffic: DNS, httpx and sockets are replaced in every test.
"""
import hashlib
import hmac
import json
from datetime import datetime, timedelta

import httpx
import pytest

from app.models.audit import AuditLog
from app.models.event_export import EventExportDestination, EventExportOutbox
from app.models.organization import Organization
from app.models.user import User
from app.services import audit_service, connection_log_service
from app.services import event_export_service as svc
from app.services import event_export_transport as tr
from app.utils import secret_box

NOW = datetime(2026, 12, 16, 12, 0, 0)
REAL_HTTP_CLIENT = tr._http_client  # before the autouse fixture replaces them
REAL_TCP_SEND = tr._tcp_send


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Every host resolves to a public test address; nothing may open a real socket."""
    monkeypatch.setattr(tr, "_resolve", lambda host, port: ["203.0.113.10"])

    def forbidden(*a, **k):
        raise AssertionError("real network")

    monkeypatch.setattr(tr, "_http_client", forbidden)
    monkeypatch.setattr(tr, "_udp_send", forbidden)
    monkeypatch.setattr(tr, "_tcp_send", forbidden)


def _dest(db, kind="webhook", *, enabled=True, orgs=None, prefixes=None, connection=False,
          header_value=None, hmac_secret=None, **config):
    if kind == "webhook":
        config = {"url": "https://siem.example.com/intake", "format": "json"} | config
    else:
        config = {"host": "syslog.example.com", "port": 6514, "transport": "udp", "format": "json",
                  "facility": 13} | config
    d = EventExportDestination(
        name=f"{kind}-dest", kind=kind, enabled=enabled, config=json.dumps(config),
        header_value=secret_box.encrypt(header_value, secret_box.SIEM) if header_value else None,
        hmac_secret=secret_box.encrypt(hmac_secret, secret_box.SIEM) if hmac_secret else None,
        org_ids=json.dumps(orgs) if orgs is not None else None,
        action_prefixes=json.dumps(prefixes) if prefixes is not None else None,
        connection_events=connection,
    )
    db.add(d)
    db.commit()
    return d


def _user(db, username="ana"):
    u = User(username=username, password_hash="x", is_admin=True, role="admin")
    db.add(u)
    db.commit()
    return u


def _queued(db, dest=None):
    q = db.query(EventExportOutbox)
    if dest is not None:
        q = q.filter(EventExportOutbox.destination_id == dest.id)
    return q.order_by(EventExportOutbox.id).all()


# --- event format and queueing -------------------------------------------------------------

def test_no_destination_queues_nothing(db):
    audit_service.log(db, "device.approve", details={"x": 1})
    assert db.query(AuditLog).count() == 1
    assert _queued(db) == []


def test_audit_event_has_the_v1_format(db):
    dest = _dest(db)
    user = _user(db)
    audit_service.log(db, "user.update", user_id=user.id, target_type="user", target_id=user.id,
                      details={"role": "viewer"}, ip_address="198.51.100.4",
                      changes={"role": {"old": "admin", "new": "viewer"}})
    [row] = _queued(db, dest)
    entry = db.query(AuditLog).one()
    event = json.loads(row.event)
    assert set(event) == {"version", "id", "type", "timestamp", "org_id", "org_name", "actor", "action",
                          "target", "details", "changes", "severity"}
    assert event["version"] == 1
    assert event["id"] == f"audit:{entry.id}"
    assert event["type"] == "audit"
    assert event["timestamp"].endswith("Z")
    datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00"))
    assert event["org_id"] == 1 and event["org_name"] == db.get(Organization, 1).name
    assert event["actor"] == {"user_id": user.id, "username": "ana", "ip": "198.51.100.4", "device_id": None}
    assert event["action"] == "user.update"
    assert event["target"] == {"type": "user", "id": user.id, "name": "ana"}
    assert event["details"] == {"role": "viewer"}
    assert event["changes"] == {"role": {"old": "admin", "new": "viewer"}}
    assert event["severity"] == "info"
    assert row.status == "pending" and row.attempts == 0


def test_secrets_in_details_are_masked(db):
    _dest(db)
    audit_service.log(db, "x.y", details={"token": "nlt_abc", "nested": {"password": "p"}, "secret": "changed"})
    event = json.loads(_queued(db)[0].event)
    assert event["details"] == {"token": "••••", "nested": {"password": "••••"}, "secret": "changed"}


def test_one_row_per_enabled_destination_that_accepts_it(db):
    a = _dest(db)
    b = _dest(db, "syslog")
    _dest(db, enabled=False)
    only_auth = _dest(db, prefixes=["auth.", "device."])
    other_org = _dest(db, orgs=[2])
    audit_service.log(db, "device.delete", details={"name": "pc"})
    assert {r.destination_id for r in _queued(db)} == {a.id, b.id, only_auth.id}
    audit_service.log(db, "policy.update")
    assert len(_queued(db, only_auth)) == 1
    assert _queued(db, other_org) == []


def test_org_filter(db):
    db.add(Organization(id=2, name="Acme", slug="acme"))
    db.commit()
    acme = _dest(db, orgs=[2])
    audit_service.log(db, "device.approve", org_id=2)
    audit_service.log(db, "device.approve", org_id=1)
    [row] = _queued(db, acme)
    assert json.loads(row.event)["org_name"] == "Acme"


def test_connection_events_only_where_asked(db):
    plain = _dest(db)
    conn = _dest(db, connection=True, prefixes=["connection.handshake"])
    connection_log_service.log_connection(db, "handshake", "Peer 'pc' connected", peer_name="pc",
                                          peer_ip="100.169.0.5", severity="info", source_ip="198.51.100.9:51820",
                                          details={"rx_bytes": 1})
    connection_log_service.log_connection(db, "disconnect", "gone", severity="warning")
    assert _queued(db, plain) == []
    [row] = _queued(db, conn)
    event = json.loads(row.event)
    assert event["type"] == "connection" and event["action"] == "connection.handshake"
    assert event["id"].startswith("connection:")
    assert event["target"] == {"type": None, "id": None, "name": "pc"}
    assert event["details"]["message"] == "Peer 'pc' connected" and event["details"]["rx_bytes"] == 1
    assert event["actor"]["ip"] == "198.51.100.9:51820"


def test_a_broken_event_never_breaks_the_request(db, monkeypatch):
    _dest(db)

    def boom(*a, **k):
        raise RuntimeError("bug")

    monkeypatch.setattr(svc, "audit_event", boom)
    audit_service.log(db, "device.approve")
    assert db.query(AuditLog).count() == 1
    assert _queued(db) == []


# --- worker --------------------------------------------------------------------------------

@pytest.fixture
def sent(monkeypatch):
    calls = []
    state = {"error": None}

    def fake_send(dest, events):
        calls.append((dest.id, events))
        if state["error"]:
            raise tr.DeliveryError(state["error"])

    monkeypatch.setattr(svc, "send", fake_send)
    return calls, state


def _enqueue(db, dest, n, when=NOW):
    for i in range(n):
        db.add(EventExportOutbox(destination_id=dest.id, event=json.dumps({"id": f"audit:{i}", "action": "a"}),
                                 status="pending", attempts=0, next_attempt_at=when, created_at=when))
    db.commit()


def test_worker_sends_in_batches_and_marks_delivered(db, sent, monkeypatch):
    calls, _ = sent
    monkeypatch.setattr(svc, "BATCH_SIZE", 3)
    dest = _dest(db)
    _enqueue(db, dest, 5)
    svc.run_once(db, NOW)
    assert [len(e) for _, e in calls] == [3]
    assert [r.status for r in _queued(db)] == ["delivered"] * 3 + ["pending"] * 2
    svc.run_once(db, NOW)
    assert [r.status for r in _queued(db)] == ["delivered"] * 5
    db.refresh(dest)
    assert dest.last_success_at is not None and dest.last_error is None


def test_worker_retries_with_exponential_backoff_then_fails(db, sent, monkeypatch):
    calls, state = sent
    state["error"] = "HTTP 503"
    dest = _dest(db)
    _enqueue(db, dest, 1)
    svc.run_once(db, NOW)
    [row] = _queued(db)
    assert row.status == "pending" and row.attempts == 1 and row.last_error == "HTTP 503"
    first = row.next_attempt_at
    assert timedelta(seconds=29) < first - NOW < timedelta(minutes=5)
    db.refresh(dest)
    assert dest.last_error == "HTTP 503" and dest.last_error_at is not None
    # Not due yet: nothing is sent.
    svc.run_once(db, NOW)
    assert len(calls) == 1
    assert svc.backoff(1) == timedelta(seconds=30) and svc.backoff(2) == timedelta(seconds=60)
    assert svc.backoff(20) == timedelta(hours=1)
    for _ in range(svc.MAX_ATTEMPTS - 1):
        db.refresh(row)
        svc.run_once(db, row.next_attempt_at + timedelta(seconds=1))
    db.refresh(row)
    assert row.status == "failed" and row.attempts == svc.MAX_ATTEMPTS


def test_disabled_destination_keeps_its_queue(db, sent):
    calls, _ = sent
    dest = _dest(db, enabled=False)
    _enqueue(db, dest, 2)
    svc.run_once(db, NOW)
    assert calls == [] and [r.status for r in _queued(db)] == ["pending", "pending"]


def test_one_failing_destination_does_not_stop_the_others(db, monkeypatch):
    bad, good = _dest(db), _dest(db, "syslog")
    _enqueue(db, bad, 1)
    _enqueue(db, good, 1)

    def fake_send(dest, events):
        if dest.id == bad.id:
            raise RuntimeError("bug")

    monkeypatch.setattr(svc, "send", fake_send)
    svc.run_once(db, NOW)
    assert _queued(db, good)[0].status == "delivered"
    bad_row = _queued(db, bad)[0]
    assert bad_row.status == "pending" and bad_row.last_error == "Error inesperado (RuntimeError)"


def test_queue_cap_drops_the_oldest_and_counts_them(db, sent, monkeypatch):
    monkeypatch.setattr(svc, "MAX_QUEUE", 3)
    dest, other = _dest(db, enabled=False), _dest(db, enabled=False)
    _enqueue(db, dest, 5)
    _enqueue(db, other, 2)
    svc.run_once(db, NOW)
    left = _queued(db, dest)
    assert [json.loads(r.event)["id"] for r in left] == ["audit:2", "audit:3", "audit:4"]
    db.refresh(dest)
    db.refresh(other)
    assert dest.dropped_count == 2 and other.dropped_count == 0
    assert svc.status(db, dest) == {"last_success_at": None, "last_error": None, "last_error_at": None,
                                    "queued": 3, "failed": 0, "dropped": 2}


def test_done_rows_are_pruned_after_seven_days(db, sent):
    dest = _dest(db, enabled=False)
    old = NOW - timedelta(days=8)
    for status, delivered in (("delivered", old), ("delivered", NOW - timedelta(days=1)), ("failed", None), ("pending", None)):
        db.add(EventExportOutbox(destination_id=dest.id, event="{}", status=status, attempts=0,
                                 next_attempt_at=old, created_at=old, delivered_at=delivered))
    db.commit()
    svc.run_once(db, NOW)
    assert sorted(r.status for r in _queued(db)) == ["delivered", "pending"]


def test_deleting_a_destination_drops_its_queue(db):
    dest = _dest(db)
    _enqueue(db, dest, 2)
    db.query(EventExportOutbox).filter(EventExportOutbox.destination_id == dest.id).delete()
    db.delete(dest)
    db.commit()
    assert _queued(db) == []


# --- webhook transport ---------------------------------------------------------------------

def _mock_http(monkeypatch, handler):
    seen = []

    def wrapped(request):
        seen.append(request)
        return handler(request)

    monkeypatch.setattr(tr, "_http_client",
                        lambda: httpx.Client(transport=httpx.MockTransport(wrapped), follow_redirects=False))
    return seen


EVENTS = [{"version": 1, "id": "audit:1", "action": "device.approve"},
          {"version": 1, "id": "audit:2", "action": "auth.login"}]


def test_webhook_posts_json_with_auth_header_and_signature(db, monkeypatch):
    seen = _mock_http(monkeypatch, lambda r: httpx.Response(202))
    dest = _dest(db, header_name="DD-API-KEY", header_value="k3y", hmac_secret="s3cret")
    svc.send(dest, EVENTS)
    [req] = seen
    assert str(req.url) == "https://siem.example.com/intake"
    assert req.headers["DD-API-KEY"] == "k3y"
    assert req.headers["content-type"] == "application/json"
    assert json.loads(req.content) == EVENTS
    sig = req.headers[tr.SIGNATURE_HEADER]
    ts, v1 = (part.split("=", 1)[1] for part in sig.split(","))
    expected = hmac.new(b"s3cret", ts.encode() + b"." + req.content, hashlib.sha256).hexdigest()
    assert v1 == expected


def test_webhook_ndjson_and_no_optional_headers(db, monkeypatch):
    seen = _mock_http(monkeypatch, lambda r: httpx.Response(200))
    svc.send(_dest(db, format="ndjson"), EVENTS)
    [req] = seen
    assert req.headers["content-type"] == "application/x-ndjson"
    assert [json.loads(line) for line in req.content.decode().splitlines()] == EVENTS
    assert tr.SIGNATURE_HEADER not in req.headers and "authorization" not in req.headers


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_webhook_never_follows_redirects(db, monkeypatch, status):
    seen = _mock_http(monkeypatch, lambda r: httpx.Response(status, headers={"Location": "https://evil.example/"}))
    with pytest.raises(tr.DeliveryError, match=f"HTTP {status}"):
        svc.send(_dest(db, header_name="Authorization", header_value="Bearer x"), EVENTS)
    assert len(seen) == 1


def test_webhook_errors_never_include_the_url(db, monkeypatch):
    def timeout(request):
        raise httpx.ReadTimeout("timed out", request=request)

    _mock_http(monkeypatch, timeout)
    dest = _dest(db, url="https://siem.example.com/intake?dd-api-key=SECRETKEY")
    with pytest.raises(tr.DeliveryError) as exc:
        svc.send(dest, EVENTS)
    assert "SECRETKEY" not in str(exc.value) and "10 s" in str(exc.value)
    _mock_http(monkeypatch, lambda r: httpx.Response(500))
    with pytest.raises(tr.DeliveryError, match="HTTP 500"):
        svc.send(dest, EVENTS)


def test_real_client_has_timeout_and_no_redirects():
    c = REAL_HTTP_CLIENT()
    try:
        assert c.follow_redirects is False
        assert c.timeout.read == 10.0 and c.timeout.connect == 10.0
    finally:
        c.close()


@pytest.mark.parametrize("ip", ["127.0.0.1", "169.254.169.254", "::1", "0.0.0.0", "224.0.0.1",
                                "::ffff:127.0.0.1", "fe80::1", "0.1.2.3"])
def test_blocked_addresses(db, monkeypatch, ip):
    monkeypatch.setattr(tr, "_resolve", lambda host, port: [ip])
    _mock_http(monkeypatch, lambda r: httpx.Response(200))
    with pytest.raises(tr.DeliveryError, match="no permitida"):
        svc.send(_dest(db), EVENTS)
    with pytest.raises(tr.DeliveryError, match="no permitida"):
        svc.send(_dest(db, "syslog"), EVENTS)


def test_private_addresses_are_allowed(monkeypatch):
    for ip in ("10.0.0.5", "192.168.1.10", "172.16.0.1", "8.8.8.8"):
        assert tr.blocked_address(ip) is False


def test_unresolvable_host(db, monkeypatch):
    def fail(host, port):
        raise OSError("nope")

    monkeypatch.setattr(tr, "_resolve", fail)
    with pytest.raises(tr.DeliveryError, match="No se pudo resolver"):
        svc.send(_dest(db), EVENTS)


def test_http_url_is_refused_at_send_time(db):
    with pytest.raises(tr.DeliveryError, match="https"):
        svc.send(_dest(db, url="http://siem.example.com/"), EVENTS)


# --- syslog transport ----------------------------------------------------------------------

FULL = {"version": 1, "id": "audit:7", "type": "audit", "timestamp": "2026-12-16T13:05:09.123Z",
        "org_id": 1, "org_name": "Default", "actor": {"user_id": 3, "username": "ana", "ip": "203.0.113.7",
                                                      "device_id": None},
        "action": "device.approve", "target": {"type": "device", "id": 41, "name": "ana|nb"},
        "details": {"note": "a=b\nc"}, "changes": None, "severity": "info"}


def test_syslog_udp_rfc5424_json(db, monkeypatch):
    got = []
    monkeypatch.setattr(tr, "_udp_send", lambda ip, port, datagrams: got.append((ip, port, datagrams)))
    monkeypatch.setattr(tr.settings, "server_endpoint", "vpn.acme.com:51820")
    svc.send(_dest(db, "syslog", port=514), [FULL, FULL])
    [(ip, port, datagrams)] = got
    assert (ip, port) == ("203.0.113.10", 514) and len(datagrams) == 2
    msg = datagrams[0].decode()
    header, payload = msg.split(" - ", 1)[0], msg.split(" device.approve - ", 1)[1]
    assert header == "<110>1 2026-12-16T13:05:09.123Z vpn.acme.com netloom"  # 13*8+6
    assert json.loads(payload) == FULL


def test_syslog_tcp_uses_octet_counting(db, monkeypatch):
    got = {}

    def fake_tcp(ip, port, host, payload, tls, ca_pem):
        got.update(ip=ip, host=host, payload=payload, tls=tls, ca=ca_pem)

    monkeypatch.setattr(tr, "_tcp_send", fake_tcp)
    svc.send(_dest(db, "syslog", transport="tcp", format="cef"), [FULL])
    first = tr.syslog_message({"format": "cef", "facility": 13}, FULL)
    assert got["payload"] == str(len(first)).encode() + b" " + first
    assert got["tls"] is False and got["host"] == "syslog.example.com"


def test_syslog_tls_wraps_with_server_name_and_custom_ca(db, monkeypatch):
    calls = {}

    class FakeSock:
        def sendall(self, data):
            calls["data"] = data

        def close(self):
            calls["closed"] = True

    class FakeCtx:
        def wrap_socket(self, sock, server_hostname):
            calls["sni"] = server_hostname
            return FakeSock()

    monkeypatch.setattr(tr.socket, "create_connection", lambda addr, timeout: calls.update(addr=addr, timeout=timeout) or FakeSock())
    monkeypatch.setattr(tr, "_tls_context", lambda ca: calls.update(ca=ca) or FakeCtx())
    monkeypatch.setattr(tr, "_tcp_send", REAL_TCP_SEND)
    svc.send(_dest(db, "syslog", transport="tls", ca_pem="-----BEGIN CERTIFICATE-----x"), [FULL])
    assert calls["addr"] == ("203.0.113.10", 6514) and calls["timeout"] == 10.0
    assert calls["sni"] == "syslog.example.com" and calls["ca"].startswith("-----BEGIN")
    assert calls["closed"] is True and calls["data"].split(b" ", 1)[1].startswith(b"<110>1 ")


def test_syslog_connection_errors_are_delivery_errors(db, monkeypatch):
    def refused(*a, **k):
        raise ConnectionRefusedError(111, "Connection refused")

    monkeypatch.setattr(tr, "_tcp_send", refused)
    with pytest.raises(tr.DeliveryError, match="Connection refused"):
        svc.send(_dest(db, "syslog", transport="tcp"), [FULL])


def test_cef_escapes_header_and_extension():
    line = tr.cef(FULL)
    assert line.startswith("CEF:0|NetLoom|NetLoom|")
    assert "|device.approve|device.approve|3|" in line
    assert "rt=1797426309123" in line
    assert "suser=ana" in line and "suid=3" in line and "src=203.0.113.7" in line
    assert "cs3=ana|nb" in line  # pipes are only special in the header
    assert "cs1Label=orgName cs1=Default" in line and "cn1=1" in line
    assert '"note":"a\\=b\\\\nc"' in line  # "=" escaped, the JSON "\n" escape gets its backslash doubled
    weird = dict(FULL, action="a|b")
    assert "|a\\|b|a\\|b|" in tr.cef(weird)
    assert "\n" not in tr.cef(dict(FULL, details={"x": "line1\nline2"}))
    severities = {s: tr.cef(dict(FULL, severity=s)).split("|")[6] for s in ("info", "warning", "error", "critical")}
    assert severities == {"info": "3", "warning": "6", "error": "8", "critical": "10"}


# --- background loop -----------------------------------------------------------------------

def test_worker_loop_runs_only_on_the_leader(monkeypatch):
    import asyncio
    from contextlib import nullcontext

    from app import main

    ran = []
    monkeypatch.setattr(svc, "run_once", lambda db: ran.append(db))
    monkeypatch.setattr(svc, "INTERVAL", 0)
    monkeypatch.setattr(main, "SessionLocal", lambda: nullcontext("session"))
    answers = iter([False, True, False])

    async def fake_is_leader():
        try:
            return next(answers)
        except StopIteration:
            raise asyncio.CancelledError from None

    monkeypatch.setattr(main, "is_leader", fake_is_leader)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main.watch_event_export())
    assert ran == ["session"]
