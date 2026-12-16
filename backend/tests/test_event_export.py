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
REAL_RESOLVE = tr._resolve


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
        return [None] * len(events)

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
    assert [len(e) for _, e in calls] == [3, 2]  # a full batch: another one in the same pass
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
        return [None] * len(events)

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
    dest, other = _dest(db), _dest(db, "syslog")
    _enqueue(db, dest, 2)
    _enqueue(db, other, 1)
    svc.delete_destination(db, dest)  # what DELETE /destinations/{id} calls
    assert db.get(EventExportDestination, dest.id) is None
    assert [r.destination_id for r in _queued(db)] == [other.id]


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
    assert str(req.url) == "https://203.0.113.10/intake"  # the checked address, not a new lookup
    assert req.headers["host"] == "siem.example.com"
    assert req.extensions["sni_hostname"] == "siem.example.com"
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


def test_real_client_has_timeout_no_redirects_and_ignores_proxy_env(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:3128")
    monkeypatch.setenv("ALL_PROXY", "http://proxy.example:3128")
    c = REAL_HTTP_CLIENT()
    try:
        assert c.follow_redirects is False
        assert c.timeout.read == 10.0 and c.timeout.connect == 10.0
        assert c.trust_env is False
        assert c._mounts == {}  # no proxy transport picked up from the environment
    finally:
        c.close()


def test_real_client_connects_to_the_pinned_ip_and_verifies_tls_for_the_name(db, monkeypatch):
    """Through real httpx/httpcore with a fake network backend: TCP goes to the checked IP, the TLS
    handshake uses (and the default context verifies) the configured name."""
    import ssl

    import httpcore

    seen = {}

    class Stream:
        def start_tls(self, ssl_context, server_hostname=None, timeout=None):
            seen.update(ctx=ssl_context, sni=server_hostname)
            raise httpcore.ConnectError("stop here")

        def close(self):
            pass

    class Backend(httpcore.NetworkBackend):
        def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
            seen.update(host=host, port=port)
            return Stream()

    def client():
        c = REAL_HTTP_CLIENT()
        c._transport._pool._network_backend = Backend()
        return c

    monkeypatch.setattr(tr, "_http_client", client)
    with pytest.raises(tr.DeliveryError, match="Error de conexión"):
        svc.send(_dest(db, url="https://siem.example.com:8443/intake"), EVENTS)
    assert (seen["host"], seen["port"]) == ("203.0.113.10", 8443)
    assert seen["sni"] == "siem.example.com"
    assert seen["ctx"].check_hostname is True and seen["ctx"].verify_mode == ssl.CERT_REQUIRED


def test_dns_rebinding_goes_to_the_first_checked_address(db, monkeypatch):
    """getaddrinfo answers a public address and then 127.0.0.1: the request goes to the first one,
    and nothing resolves the name again."""
    lookups = []

    def fake_getaddrinfo(host, port, *a, **k):
        lookups.append(host)
        return [(2, 1, 6, "", ("203.0.113.10", port)), (2, 1, 6, "", ("127.0.0.1", port))]

    monkeypatch.setattr(tr, "_resolve", REAL_RESOLVE)
    monkeypatch.setattr(tr.socket, "getaddrinfo", fake_getaddrinfo)
    seen = _mock_http(monkeypatch, lambda r: httpx.Response(200))
    assert svc.send(_dest(db), EVENTS) == [None, None]
    assert [r.url.host for r in seen] == ["203.0.113.10"]
    assert lookups == ["siem.example.com"]


@pytest.mark.parametrize("ip", ["127.0.0.1", "169.254.169.254", "::1", "0.0.0.0", "224.0.0.1",
                                "::ffff:127.0.0.1", "fe80::1", "0.1.2.3", "fd00:ec2::254",
                                "100.100.100.200", "192.0.0.192"])
def test_blocked_addresses(db, monkeypatch, ip):
    monkeypatch.setattr(tr, "_resolve", lambda host, port: [ip])
    _mock_http(monkeypatch, lambda r: httpx.Response(200))
    with pytest.raises(tr.DeliveryError, match="no permitida"):
        svc.send(_dest(db), EVENTS)
    with pytest.raises(tr.DeliveryError, match="no permitida"):
        svc.send(_dest(db, "syslog"), EVENTS)


def test_private_addresses_are_allowed(monkeypatch):
    # CGNAT stays allowed: only the metadata address inside 100.64.0.0/10 is blocked.
    for ip in ("10.0.0.5", "192.168.1.10", "172.16.0.1", "8.8.8.8", "100.64.1.1", "100.100.100.201"):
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
    monkeypatch.setattr(tr, "_udp_send", lambda ip, port, datagrams: got.append((ip, port, datagrams)) or [None] * len(datagrams))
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

    def fake_tcp(ip, port, host, frames, tls, ca_pem):
        got.update(ip=ip, host=host, frames=frames, tls=tls, ca=ca_pem)
        return [None] * len(frames)

    monkeypatch.setattr(tr, "_tcp_send", fake_tcp)
    svc.send(_dest(db, "syslog", transport="tcp", format="cef"), [FULL])
    first = tr.syslog_message({"format": "cef", "facility": 13}, FULL)
    assert got["frames"] == [str(len(first)).encode() + b" " + first]
    assert got["tls"] is False and got["host"] == "syslog.example.com"


def test_syslog_tls_wraps_with_server_name_and_custom_ca(db, monkeypatch):
    calls = {}

    class FakeSock:
        def sendall(self, data):
            calls.setdefault("data", []).append(data)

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
    assert calls["closed"] is True and calls["data"][0].split(b" ", 1)[1].startswith(b"<110>1 ")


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


# --- review fixes: per-event results, size caps, breaker, deadline ---------------------------

REAL_UDP_SEND = tr._udp_send


def test_rolling_back_the_audit_write_drops_its_outbox_rows(db):
    _dest(db)
    entry = AuditLog(org_id=1, action="device.approve")
    db.add(entry)
    svc.enqueue_audit(db, entry)
    db.flush()
    assert db.query(EventExportOutbox).count() == 1  # flushed in this transaction
    db.rollback()
    assert db.query(EventExportOutbox).count() == 0 and db.query(AuditLog).count() == 0


def test_udp_sends_each_datagram_and_reports_each_result(monkeypatch):
    sent = []

    class Sock:
        def __init__(self, *a):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def settimeout(self, t):
            pass

        def sendto(self, data, addr):
            if data == b"bad":
                raise OSError(90, "Message too long")
            sent.append(data)

    monkeypatch.setattr(tr.socket, "socket", Sock)
    assert REAL_UDP_SEND("203.0.113.10", 514, [b"a", b"bad", b"c"]) == [None, "Error de conexión (Message too long)", None]
    assert sent == [b"a", b"c"]


def test_tcp_failure_midway_fails_only_the_rest(monkeypatch):
    class Sock:
        n = 0

        def sendall(self, data):
            Sock.n += 1
            if Sock.n == 2:
                raise BrokenPipeError(32, "Broken pipe")

        def close(self):
            pass

    monkeypatch.setattr(tr.socket, "create_connection", lambda addr, timeout: Sock())
    assert REAL_TCP_SEND("203.0.113.10", 514, "h", [b"1", b"2", b"3"], False, None) == [
        None, "Error de conexión (Broken pipe)", "Error de conexión (Broken pipe)"]


def test_worker_records_syslog_results_per_row(db, monkeypatch):
    dest = _dest(db, "syslog")
    _enqueue(db, dest, 3)
    monkeypatch.setattr(tr, "_udp_send", lambda ip, port, d: [None, "Error de conexión (Message too long)", None])
    svc.run_once(db, NOW)
    rows = _queued(db, dest)
    assert [r.status for r in rows] == ["delivered", "pending", "delivered"]
    assert rows[1].attempts == 1 and rows[0].attempts == 0
    db.refresh(dest)
    # It reached the server: no breaker, but the error is shown.
    assert dest.consecutive_failures == 0 and dest.last_success_at == NOW
    assert dest.last_error == "Error de conexión (Message too long)"


@pytest.mark.parametrize("transport,limit", [("udp", tr.UDP_MAX), ("tcp", tr.TCP_MAX), ("tls", tr.TCP_MAX)])
@pytest.mark.parametrize("fmt", ["json", "cef"])
def test_syslog_messages_are_capped_with_a_marker(transport, limit, fmt):
    big = dict(FULL, details={"blob": "x" * (limit + 10)}, changes={"f": {"old": "y" * 5000, "new": "z"}})
    msg = tr.syslog_message({"format": fmt, "transport": transport}, big)
    assert len(msg) <= limit
    assert b"truncated" in msg
    if fmt == "json":
        payload = json.loads(msg.decode().split(" device.approve - ", 1)[1])
        assert payload["details"]["truncated"] is True and payload["details"]["bytes"] > limit
        assert payload["id"] == "audit:7"
    small = tr.syslog_message({"format": fmt, "transport": transport}, FULL)
    assert b"truncated" not in small


def test_syslog_message_is_cut_as_last_resort():
    huge = dict(FULL, target={"type": "device", "id": 1, "name": "n" * 100_000}, org_name="o" * 100_000)
    assert len(tr.syslog_message({"format": "json", "transport": "udp"}, huge)) == tr.UDP_MAX


def test_webhook_4xx_retries_one_by_one_and_only_the_bad_event_fails(db, monkeypatch):
    def handler(request):
        body = json.loads(request.content)
        return httpx.Response(400 if any(e["id"] == "audit:2" for e in body) else 200)

    seen = _mock_http(monkeypatch, handler)
    events = [{"id": "audit:1"}, {"id": "audit:2"}, {"id": "audit:3"}]
    assert svc.send(_dest(db), events) == [None, "HTTP 400", None]
    assert len(seen) == 4  # the batch, then one per event


@pytest.mark.parametrize("code", [408, 429, 500, 503])
def test_webhook_busy_or_server_errors_fail_the_batch_without_splitting(db, monkeypatch, code):
    seen = _mock_http(monkeypatch, lambda r: httpx.Response(code))
    with pytest.raises(tr.DeliveryError, match=f"HTTP {code}"):
        svc.send(_dest(db), EVENTS)
    assert len(seen) == 1


def test_worker_backs_off_only_the_rejected_webhook_row(db, monkeypatch):
    dest = _dest(db)
    _enqueue(db, dest, 3)  # ids audit:0..2
    _mock_http(monkeypatch, lambda r: httpx.Response(
        422 if any(e["id"] == "audit:1" for e in json.loads(r.content)) else 202))
    svc.run_once(db, NOW)
    rows = _queued(db, dest)
    assert [r.status for r in rows] == ["delivered", "pending", "delivered"]
    assert rows[1].last_error == "HTTP 422" and rows[1].next_attempt_at == NOW + svc.backoff(1)


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_dead_destination_is_skipped_while_the_healthy_one_delivers_every_tick(db, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(svc, "_monotonic", clock)
    dead, healthy = _dest(db), _dest(db, "syslog")
    calls = []

    def fake_send(dest, events):
        calls.append(dest.id)
        if dest.id == dead.id:
            clock.t += 10  # a blackholed host: the whole timeout
            raise tr.DeliveryError("Tiempo de espera agotado (10 s)")
        return [None] * len(events)

    monkeypatch.setattr(svc, "send", fake_send)
    for tick in range(6):  # every 5 s for 30 s
        now = NOW + timedelta(seconds=5 * tick)
        _enqueue(db, dead, 1, when=now)
        _enqueue(db, healthy, 1, when=now)
        svc.run_once(db, now)
        assert [r.status for r in _queued(db, healthy)] == ["delivered"] * (tick + 1)
    # The dead one was tried once; its breaker (30 s after 1 failure) kept it out since.
    assert calls.count(dead.id) == 1 and calls.count(healthy.id) == 6
    db.refresh(dead)
    assert dead.consecutive_failures == 1 and svc.breaker_open(dead, NOW + timedelta(seconds=29))
    assert not svc.breaker_open(dead, NOW + timedelta(seconds=30))
    svc.run_once(db, NOW + timedelta(seconds=30))
    assert calls.count(dead.id) == 2
    db.refresh(dead)
    assert dead.consecutive_failures == 2  # next try 60 s later


def test_a_backlog_drains_in_several_batches_per_tick(db, sent, monkeypatch):
    calls, _ = sent
    monkeypatch.setattr(svc, "BATCH_SIZE", 2)
    dest = _dest(db)
    _enqueue(db, dest, 5)
    svc.run_once(db, NOW)
    assert [len(e) for _, e in calls] == [2, 2, 1]
    assert {r.status for r in _queued(db)} == {"delivered"}


def test_each_pass_stops_at_its_deadline(db, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(svc, "_monotonic", clock)
    monkeypatch.setattr(svc, "BATCH_SIZE", 2)
    monkeypatch.setattr(svc, "RUN_DEADLINE", 20.0)

    def slow_send(dest, events):
        clock.t += 8
        return [None] * len(events)

    monkeypatch.setattr(svc, "send", slow_send)
    dest = _dest(db)
    _enqueue(db, dest, 10)
    svc.run_once(db, NOW)  # batches start at 0, 8 and 16 s; the next one would start at 24
    assert [r.status for r in _queued(db)].count("delivered") == 6


def test_destination_deleted_while_sending(db, monkeypatch, caplog):
    dest = _dest(db)
    _enqueue(db, dest, 2)

    def send_and_delete(d, events):
        svc.delete_destination(db, d)
        return [None] * len(events)

    monkeypatch.setattr(svc, "send", send_and_delete)
    svc.run_once(db, NOW)
    assert _queued(db) == [] and db.query(EventExportDestination).count() == 0
    assert "failed" not in caplog.text
