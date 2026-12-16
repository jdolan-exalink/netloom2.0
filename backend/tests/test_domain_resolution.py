"""Resolution of domain destinations (docs/DESTINOS-DOMINIO.md). Never touches the network: the
DNS client is tested on hand-built packets and the job runs with a fake resolver."""
import json
import struct
from datetime import datetime, timedelta

import pytest

from app.models.dns_forward import DnsForward
from app.models.ip_group import IpGroup, IpGroupDomain
from app.models.network import Network
from app.models.organization import Organization
from app.models.server_config import ServerConfig
from app.services import domain_service
from app.services.domain_service import Answer, ResolveError

NOW = datetime(2026, 12, 16, 12, 0, 0)


# ── DNS client on hand-built packets ────────────────────────────────────────

def _name(n: str) -> bytes:
    return b"".join(bytes([len(p)]) + p.encode() for p in n.split(".")) + b"\0"


def _reply(query: bytes, records: list[tuple[int, int, bytes]], rcode: int = 0, cname: str | None = None) -> bytes:
    """A reply to `query`: an optional CNAME (by name compression to the question) then records
    (type, ttl, rdata) owned by the CNAME target (compressed pointer) or the question."""
    qid = query[:2]
    question = query[12:]
    answers = b""
    count = 0
    owner = b"\xc0\x0c"
    if cname:
        target = _name(cname)
        answers += owner + struct.pack("!HHIH", 5, 1, 900, len(target)) + target
        owner = struct.pack("!H", 0xC000 | (12 + len(question) + 12))  # points at the CNAME's rdata
        count += 1
    for rtype, ttl, rdata in records:
        answers += owner + struct.pack("!HHIH", rtype, 1, ttl, len(rdata)) + rdata
        count += 1
    flags = 0x8180 | rcode
    return qid + struct.pack("!HHHHH", flags, 1, count, 0, 0) + question + answers


def test_query_asks_for_the_name_and_type():
    q = domain_service.build_query("intranet.empresa.com", domain_service.A, qid=0x1234)
    assert q[:2] == b"\x12\x34"
    assert q[12:] == _name("intranet.empresa.com") + struct.pack("!HH", 1, 1)
    assert struct.unpack("!H", q[2:4])[0] & 0x0100  # recursion desired


def test_parses_addresses_through_a_cname_with_their_ttl():
    q = domain_service.build_query("www.empresa.com", domain_service.A, qid=7)
    reply = _reply(q, [(1, 120, bytes([10, 0, 0, 5])), (1, 80, bytes([10, 0, 0, 6]))], cname="web.empresa.com")
    rcode, records = domain_service.parse_reply(reply, 7)
    assert rcode == 0
    assert records == [("10.0.0.5", 120), ("10.0.0.6", 80)]


def test_parses_aaaa_records():
    q = domain_service.build_query("v6.empresa.com", domain_service.AAAA, qid=9)
    addr = bytes.fromhex("20010db8000000000000000000000005")
    rcode, records = domain_service.parse_reply(_reply(q, [(28, 300, addr)]), 9)
    assert records == [("2001:db8::5", 300)]


def test_a_reply_for_another_query_is_rejected():
    q = domain_service.build_query("x.empresa.com", domain_service.A, qid=1)
    with pytest.raises(ResolveError):
        domain_service.parse_reply(_reply(q, []), 2)


def test_resolve_name_merges_a_and_aaaa_and_reports_nxdomain(monkeypatch):
    sent = []

    def fake_forward(msg, servers, timeout=2.0):
        sent.append((struct.unpack("!H", msg[-4:-2])[0], tuple(servers)))
        qtype = struct.unpack("!H", msg[-4:-2])[0]
        if qtype == 1:
            return _reply(msg, [(1, 600, bytes([192, 168, 1, 20])), (1, 100, bytes([192, 168, 1, 10]))])
        return _reply(msg, [(28, 50, bytes.fromhex("20010db8000000000000000000000001"))])

    monkeypatch.setattr(domain_service, "_forward", fake_forward)
    answer = domain_service.resolve_name("intranet.empresa.com", ["10.0.0.53"])
    assert answer.ips == ["192.168.1.10", "192.168.1.20", "2001:db8::1"]
    assert answer.ttl == 50
    assert sent == [(1, ("10.0.0.53",)), (28, ("10.0.0.53",))]

    monkeypatch.setattr(domain_service, "_forward", lambda msg, servers, timeout=2.0: _reply(msg, [], rcode=3))
    with pytest.raises(ResolveError, match="NXDOMAIN"):
        domain_service.resolve_name("nada.empresa.com", ["10.0.0.53"])

    monkeypatch.setattr(domain_service, "_forward", lambda msg, servers, timeout=2.0: _reply(msg, []))
    with pytest.raises(ResolveError):
        domain_service.resolve_name("vacio.empresa.com", ["10.0.0.53"])


# ── The job ─────────────────────────────────────────────────────────────────

@pytest.fixture
def setup(db, monkeypatch):
    applied = []
    from app.services import sync_service
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda db: applied.append(True))
    db.add(ServerConfig(private_key="k", public_key="p", address="100.79.0.1/16", endpoint="vpn",
                        dns_upstream="9.9.9.9"))
    net = Network(name="Planta", subnet="10.10.10.0/24")
    db.add(net)
    db.flush()
    res = IpGroup(name="Intranet", network_id=net.id)
    db.add(res)
    db.flush()
    exact = IpGroupDomain(ip_group_id=res.id, name="intranet.empresa.com")
    wild = IpGroupDomain(ip_group_id=res.id, name="*.empresa.local")
    db.add_all([exact, wild])
    db.commit()
    return dict(db=db, res=res, exact=exact, wild=wild, applied=applied)


class FakeResolver:
    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def __call__(self, name, servers):
        self.calls.append((name, list(servers)))
        a = self.answers[name] if isinstance(self.answers, dict) else self.answers
        if isinstance(a, Exception):
            raise a
        return a


def test_resolves_exact_names_only_and_reapplies(setup):
    db, exact = setup["db"], setup["exact"]
    resolver = FakeResolver(Answer(["10.10.10.5", "2001:db8::5"], ttl=120))
    assert domain_service.run_due(db, now=NOW, resolver=resolver) == 1
    assert resolver.calls == [("intranet.empresa.com", ["9.9.9.9"])]
    db.refresh(exact)
    assert exact.ips == ["10.10.10.5", "2001:db8::5"]
    assert exact.resolved_at == NOW and exact.last_attempt_at == NOW
    assert exact.next_resolve_at == NOW + timedelta(seconds=120)
    assert exact.last_error is None
    assert setup["applied"] == [True]
    assert setup["wild"].ips == [] and setup["wild"].last_attempt_at is None


def test_nothing_due_means_nothing_resolved(setup):
    db, exact = setup["db"], setup["exact"]
    exact.next_resolve_at = NOW + timedelta(minutes=1)
    db.commit()
    resolver = FakeResolver(Answer(["10.10.10.5"], ttl=120))
    assert domain_service.run_due(db, now=NOW, resolver=resolver) == 0
    assert resolver.calls == []


@pytest.mark.parametrize("ttl, expected", [(5, 60), (120, 120), (86400, 3600), (None, 300)])
def test_ttl_is_bounded(setup, ttl, expected):
    db, exact = setup["db"], setup["exact"]
    domain_service.run_due(db, now=NOW, resolver=FakeResolver(Answer(["10.10.10.5"], ttl=ttl)))
    db.refresh(exact)
    assert exact.next_resolve_at == NOW + timedelta(seconds=expected)


def test_same_addresses_do_not_reapply(setup):
    db, exact = setup["db"], setup["exact"]
    exact.resolved_ips = json.dumps(["10.10.10.5"])
    db.commit()
    assert domain_service.run_due(db, now=NOW, resolver=FakeResolver(Answer(["10.10.10.5"], ttl=300))) == 0
    assert setup["applied"] == []
    db.refresh(exact)
    assert exact.resolved_at == NOW


def test_at_most_32_addresses_ipv4_first(setup):
    db, exact = setup["db"], setup["exact"]
    many = [f"2001:db8::{i:x}" for i in range(10)] + [f"10.20.{i // 250}.{i % 250 + 1}" for i in range(40)]
    domain_service.run_due(db, now=NOW, resolver=FakeResolver(Answer(many, ttl=300)))
    db.refresh(exact)
    assert len(exact.ips) == 32
    assert all(":" not in ip for ip in exact.ips)
    assert exact.ips[0] == "10.20.0.1"


def test_failure_keeps_the_last_good_addresses_and_records_the_error(setup):
    db, exact = setup["db"], setup["exact"]
    exact.resolved_ips = json.dumps(["10.10.10.5"])
    exact.resolved_at = NOW - timedelta(hours=23)
    db.commit()
    resolver = FakeResolver(ResolveError("SERVFAIL: el DNS no contestó"))
    assert domain_service.run_due(db, now=NOW, resolver=resolver) == 0
    db.refresh(exact)
    assert exact.ips == ["10.10.10.5"]
    assert exact.last_error == "SERVFAIL: el DNS no contestó"
    assert exact.last_attempt_at == NOW
    assert exact.resolved_at == NOW - timedelta(hours=23)
    assert exact.next_resolve_at == NOW + timedelta(seconds=60)
    assert setup["applied"] == []


def test_failure_after_24_hours_drops_the_addresses(setup):
    db, exact = setup["db"], setup["exact"]
    exact.resolved_ips = json.dumps(["10.10.10.5"])
    exact.resolved_at = NOW - timedelta(hours=24, minutes=1)
    db.commit()
    assert domain_service.run_due(db, now=NOW, resolver=FakeResolver(ResolveError("NXDOMAIN"))) == 1
    db.refresh(exact)
    assert exact.ips == []
    assert exact.last_error == "NXDOMAIN"
    assert setup["applied"] == [True]


def test_success_clears_the_error(setup):
    db, exact = setup["db"], setup["exact"]
    exact.last_error = "NXDOMAIN"
    db.commit()
    domain_service.run_due(db, now=NOW, resolver=FakeResolver(Answer(["10.10.10.5"], ttl=300)))
    db.refresh(exact)
    assert exact.last_error is None


def test_an_unexpected_error_is_recorded_too(setup):
    db, exact = setup["db"], setup["exact"]
    domain_service.run_due(db, now=NOW, resolver=FakeResolver(OSError("network unreachable")))
    db.refresh(exact)
    assert "network unreachable" in exact.last_error


def test_split_dns_rule_of_the_organization_decides_the_servers(setup):
    db = setup["db"]
    db.add(DnsForward(org_id=1, domain="empresa.com", servers="10.10.10.53,10.10.10.54"))
    db.add(DnsForward(org_id=1, domain="otra.com", servers="10.10.10.99"))
    db.commit()
    resolver = FakeResolver(Answer(["10.10.10.5"], ttl=300))
    domain_service.run_due(db, now=NOW, resolver=resolver)
    assert resolver.calls == [("intranet.empresa.com", ["10.10.10.53", "10.10.10.54"])]


def test_split_dns_rule_of_another_organization_is_ignored(setup):
    db = setup["db"]
    other = Organization(name="Otra", slug="otra")
    db.add(other)
    db.flush()
    db.add(DnsForward(org_id=other.id, domain="empresa.com", servers="10.99.0.53"))
    db.commit()
    resolver = FakeResolver(Answer(["10.10.10.5"], ttl=300))
    domain_service.run_due(db, now=NOW, resolver=resolver)
    assert resolver.calls == [("intranet.empresa.com", ["9.9.9.9"])]


def test_hub_upstreams_fall_back_to_the_system_resolvers(setup, monkeypatch):
    db = setup["db"]
    db.query(ServerConfig).first().dns_upstream = None
    db.commit()
    from app import dns
    monkeypatch.setattr(dns, "system_upstreams", lambda path="/etc/resolv.conf": ["127.0.0.11", "100.79.0.1"])
    resolver = FakeResolver(Answer(["10.10.10.5"], ttl=300))
    domain_service.run_due(db, now=NOW, resolver=resolver)
    assert resolver.calls == [("intranet.empresa.com", ["127.0.0.11"])]  # never the hub's own listener


def test_request_resolution_marks_exact_domains_due_and_wakes_the_job(setup):
    db, exact, res = setup["db"], setup["exact"], setup["res"]
    domain_service.reset_rate_limit()
    exact.next_resolve_at = NOW + timedelta(hours=1)
    db.commit()
    domain_service.wake.clear()
    assert domain_service.request_resolution(db, res) == 1
    db.refresh(exact)
    assert exact.next_resolve_at is None
    assert domain_service.wake.is_set()
    with pytest.raises(domain_service.TooSoon):
        domain_service.request_resolution(db, res)  # once every 30 s per resource


def _run_loop_once(monkeypatch, leader: bool) -> list:
    import asyncio

    from app import main

    calls = []
    monkeypatch.setattr(domain_service, "run_due", lambda db: calls.append(True))

    async def fake_is_leader():
        return leader

    monkeypatch.setattr(main, "is_leader", fake_is_leader)
    monkeypatch.setattr(main, "SessionLocal", lambda: _NullSession())

    async def go():
        domain_service.wake.set()  # "resolve now": the loop does not wait its interval
        try:
            await asyncio.wait_for(main.watch_domains(interval=3600), timeout=0.5)
        except asyncio.TimeoutError:
            pass

    asyncio.run(go())
    return calls


class _NullSession:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def rollback(self):
        pass


def test_the_loop_resolves_on_the_leader_when_woken(monkeypatch):
    assert _run_loop_once(monkeypatch, leader=True) == [True]


def test_a_passive_node_never_resolves(monkeypatch):
    assert _run_loop_once(monkeypatch, leader=False) == []
