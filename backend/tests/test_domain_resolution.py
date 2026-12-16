"""Resolution of domain destinations (docs/DESTINOS-DOMINIO.md). Never leaves this machine: the
DNS client is tested on hand-built packets and fake servers on 127.0.0.1, and the job runs with a
fake resolver."""
import json
import socket
import struct
import threading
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


def _question(query: bytes) -> bytes:
    """The question section of a query built by build_query (without its OPT record)."""
    end = query.index(b"\0", 12) + 5
    return query[12:end]


def _reply(query: bytes, records: list[tuple[int, int, bytes]], rcode: int = 0, cname: str | None = None,
           extra: list[tuple[bytes, int, int, bytes]] = (), tc: bool = False, question: bytes | None = None) -> bytes:
    """A reply to `query`: an optional CNAME (owner: the question) then records (type, ttl, rdata)
    owned by the CNAME target or the question, then `extra` records (owner, type, ttl, rdata)."""
    qid = query[:2]
    question = question if question is not None else _question(query)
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
    for own, rtype, ttl, rdata in extra:
        answers += own + struct.pack("!HHIH", rtype, 1, ttl, len(rdata)) + rdata
        count += 1
    flags = 0x8180 | rcode | (0x0200 if tc else 0)
    return qid + struct.pack("!HHHHH", flags, 1, count, 0, 0) + question + answers


def test_query_asks_for_the_name_and_type_with_edns0():
    q = domain_service.build_query("intranet.empresa.com", domain_service.A, qid=0x1234)
    assert q[:2] == b"\x12\x34"
    assert struct.unpack("!H", q[2:4])[0] & 0x0100  # recursion desired
    assert struct.unpack("!HHHH", q[4:12]) == (1, 0, 0, 1)  # one question, one additional (OPT)
    assert _question(q) == _name("intranet.empresa.com") + struct.pack("!HH", 1, 1)
    opt = q[12 + len(_question(q)):]
    assert opt == b"\0" + struct.pack("!HHIH", 41, 1232, 0, 0)


def test_parses_addresses_through_a_cname_with_their_ttl():
    q = domain_service.build_query("www.empresa.com", domain_service.A, qid=7)
    reply = _reply(q, [(1, 120, bytes([10, 0, 0, 5])), (1, 80, bytes([10, 0, 0, 6]))], cname="web.empresa.com")
    rcode, records, tc = domain_service.parse_reply(reply, 7, "www.empresa.com", domain_service.A)
    assert (rcode, tc) == (0, False)
    assert records == [("10.0.0.5", 120), ("10.0.0.6", 80)]


def test_records_outside_the_cname_chain_are_ignored():
    q = domain_service.build_query("www.empresa.com", domain_service.A, qid=7)
    reply = _reply(q, [(1, 120, bytes([203, 0, 113, 5]))],
                   extra=[(_name("otro.atacante.com"), 1, 300, bytes([169, 254, 169, 254]))])
    _, records, _ = domain_service.parse_reply(reply, 7, "www.empresa.com", domain_service.A)
    assert records == [("203.0.113.5", 120)]


def test_parses_aaaa_records():
    q = domain_service.build_query("v6.empresa.com", domain_service.AAAA, qid=9)
    addr = bytes.fromhex("20010db8000000000000000000000005")
    _, records, _ = domain_service.parse_reply(_reply(q, [(28, 300, addr)]), 9, "v6.empresa.com", domain_service.AAAA)
    assert records == [("2001:db8::5", 300)]


def test_a_reply_for_another_query_is_rejected():
    q = domain_service.build_query("x.empresa.com", domain_service.A, qid=1)
    with pytest.raises(ResolveError):
        domain_service.parse_reply(_reply(q, []), 2, "x.empresa.com", domain_service.A)


def test_a_reply_for_another_question_is_rejected():
    q = domain_service.build_query("x.empresa.com", domain_service.A, qid=1)
    other = _name("y.empresa.com") + struct.pack("!HH", 1, 1)
    with pytest.raises(ResolveError):
        domain_service.parse_reply(_reply(q, [(1, 60, bytes([203, 0, 113, 1]))], question=other), 1,
                                   "x.empresa.com", domain_service.A)
    with pytest.raises(ResolveError):  # same name, another type
        domain_service.parse_reply(_reply(q, []), 1, "x.empresa.com", domain_service.AAAA)


def test_resolve_name_merges_a_and_aaaa_and_reports_nxdomain(monkeypatch):
    sent = []

    def fake_forward(msg, servers, timeout=2.0, port=53):
        qtype = struct.unpack("!H", _question(msg)[-4:-2])[0]
        sent.append((qtype, tuple(servers)))
        if qtype == 1:
            return _reply(msg, [(1, 600, bytes([192, 168, 1, 20])), (1, 100, bytes([192, 168, 1, 10]))])
        return _reply(msg, [(28, 50, bytes.fromhex("20010db8000000000000000000000001"))])

    monkeypatch.setattr(domain_service, "_forward", fake_forward)
    answer = domain_service.resolve_name("intranet.empresa.com", ["10.0.0.53"])
    assert answer.ips == ["192.168.1.10", "192.168.1.20", "2001:db8::1"]
    assert answer.ttl == 50 and answer.truncated is False
    assert sent == [(1, ("10.0.0.53",)), (28, ("10.0.0.53",))]

    monkeypatch.setattr(domain_service, "_forward", lambda msg, servers, timeout=2.0, port=53: _reply(msg, [], rcode=3))
    with pytest.raises(ResolveError, match="NXDOMAIN"):
        domain_service.resolve_name("nada.empresa.com", ["10.0.0.53"])

    monkeypatch.setattr(domain_service, "_forward", lambda msg, servers, timeout=2.0, port=53: _reply(msg, []))
    with pytest.raises(ResolveError):
        domain_service.resolve_name("vacio.empresa.com", ["10.0.0.53"])


# ── DNS client against fake servers on 127.0.0.1 ────────────────────────────

class FakeDns:
    """UDP (and optionally TCP) DNS server on 127.0.0.1 answering with `udp_answer(query)`."""

    def __init__(self, udp_answer, tcp_answer=None):
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.bind(("127.0.0.1", 0))
        self.port = self.udp.getsockname()[1]
        self.tcp = None
        if tcp_answer is not None:
            self.tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.tcp.bind(("127.0.0.1", self.port))
            self.tcp.listen(1)
            threading.Thread(target=self._serve_tcp, args=(tcp_answer,), daemon=True).start()
        threading.Thread(target=self._serve_udp, args=(udp_answer,), daemon=True).start()

    def _serve_udp(self, answer):
        try:
            msg, addr = self.udp.recvfrom(4096)
        except OSError:
            return
        for reply in answer(msg):
            self.udp.sendto(reply, addr)

    def _serve_tcp(self, answer):
        try:
            conn, _ = self.tcp.accept()
        except OSError:
            return
        with conn:
            size = struct.unpack("!H", conn.recv(2))[0]
            msg = conn.recv(size)
            reply = answer(msg)
            conn.sendall(struct.pack("!H", len(reply)) + reply)

    def close(self):
        self.udp.close()
        if self.tcp:
            self.tcp.close()


def test_a_reply_with_another_id_is_ignored_until_the_right_one():
    def answer(msg):
        wrong = bytes([msg[0] ^ 0xFF, msg[1]]) + _reply(msg, [(1, 60, bytes([203, 0, 113, 66]))])[2:]
        return [wrong, _reply(msg, [(1, 60, bytes([203, 0, 113, 7]))])]

    srv = FakeDns(answer)
    try:
        q = domain_service.build_query("x.empresa.com", domain_service.A, qid=0x4242)
        reply = domain_service._forward(q, ["127.0.0.1"], timeout=2.0, port=srv.port)
        _, records, _ = domain_service.parse_reply(reply, 0x4242, "x.empresa.com", domain_service.A)
        assert records == [("203.0.113.7", 60)]
    finally:
        srv.close()


def test_a_truncated_answer_is_asked_again_over_tcp():
    srv = FakeDns(lambda msg: [_reply(msg, [(1, 60, bytes([203, 0, 113, 1]))], tc=True)],
                  tcp_answer=lambda msg: _reply(msg, [(1, 60, bytes([203, 0, 113, i])) for i in range(1, 6)]))
    try:
        q = domain_service.build_query("cdn.empresa.com", domain_service.A, qid=0x1111)
        reply = domain_service._forward(q, ["127.0.0.1"], timeout=2.0, port=srv.port)
        _, records, tc = domain_service.parse_reply(reply, 0x1111, "cdn.empresa.com", domain_service.A)
        assert tc is False and len(records) == 5
    finally:
        srv.close()


def test_no_answer_is_an_error():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))  # bound, never answers
    try:
        q = domain_service.build_query("x.empresa.com", domain_service.A)
        with pytest.raises(ResolveError):
            domain_service._forward(q, ["127.0.0.1"], timeout=0.2, port=s.getsockname()[1])
    finally:
        s.close()


def test_a_truncated_answer_never_shrinks_the_stored_set(setup):
    db, exact = setup["db"], setup["exact"]
    domain_service.run_due(db, now=NOW, resolver=FakeResolver(Answer(["203.0.113.1", "203.0.113.2"], ttl=60)))
    later = NOW + timedelta(hours=1)  # past the grace window
    domain_service.run_due(db, now=later, resolver=FakeResolver(Answer(["203.0.113.3"], ttl=60, truncated=True)))
    db.refresh(exact)
    assert exact.ipv4 == ["203.0.113.1", "203.0.113.2", "203.0.113.3"]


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
    resolver = FakeResolver(Answer(["203.0.113.5", "2001:db8::5"], ttl=120))
    assert domain_service.run_due(db, now=NOW, resolver=resolver) == 1
    assert resolver.calls == [("intranet.empresa.com", ["9.9.9.9"])]
    db.refresh(exact)
    assert exact.ips == ["203.0.113.5", "2001:db8::5"]
    assert exact.resolved_at == NOW and exact.last_attempt_at == NOW
    assert exact.next_resolve_at == NOW + timedelta(seconds=120)
    assert exact.last_error is None and exact.dropped == []
    assert setup["applied"] == [True]
    assert setup["wild"].ips == [] and setup["wild"].last_attempt_at is None


def test_nothing_due_means_nothing_resolved(setup):
    db, exact = setup["db"], setup["exact"]
    exact.next_resolve_at = NOW + timedelta(minutes=1)
    db.commit()
    resolver = FakeResolver(Answer(["203.0.113.5"], ttl=120))
    assert domain_service.run_due(db, now=NOW, resolver=resolver) == 0
    assert resolver.calls == []


@pytest.mark.parametrize("ttl, expected", [(5, 60), (120, 120), (86400, 3600), (None, 300)])
def test_ttl_is_bounded(setup, ttl, expected):
    db, exact = setup["db"], setup["exact"]
    domain_service.run_due(db, now=NOW, resolver=FakeResolver(Answer(["203.0.113.5"], ttl=ttl)))
    db.refresh(exact)
    assert exact.next_resolve_at == NOW + timedelta(seconds=expected)


def test_same_addresses_do_not_reapply(setup):
    db, exact = setup["db"], setup["exact"]
    domain_service.run_due(db, now=NOW, resolver=FakeResolver(Answer(["203.0.113.5"], ttl=300)))
    later = NOW + timedelta(minutes=5)
    assert domain_service.run_due(db, now=later, resolver=FakeResolver(Answer(["203.0.113.5"], ttl=300))) == 0
    assert setup["applied"] == [True]
    db.refresh(exact)
    assert exact.resolved_at == later


def test_aaaa_only_changes_never_reapply(setup):
    db, exact = setup["db"], setup["exact"]
    domain_service.run_due(db, now=NOW, resolver=FakeResolver(Answer(["203.0.113.5", "2001:db8::1"], ttl=300)))
    later = NOW + timedelta(minutes=5)
    assert domain_service.run_due(db, now=later, resolver=FakeResolver(Answer(["203.0.113.5", "2001:db8::2"], ttl=300))) == 0
    assert setup["applied"] == [True]
    db.refresh(exact)
    assert exact.ips == ["203.0.113.5", "2001:db8::2"]


def test_rotating_answers_keep_the_union_and_reapply_once(setup):
    """Round-robin/CDN: subsets of the same pool within the grace window are one applied set."""
    db, exact = setup["db"], setup["exact"]
    a, b, c = "203.0.113.1", "203.0.113.2", "203.0.113.3"
    domain_service.run_due(db, now=NOW, resolver=FakeResolver(Answer([a, b, c], ttl=60)))
    for i, subset in enumerate(([a, b], [b, c], [c, a]), start=1):
        when = NOW + timedelta(minutes=i)  # TTL 60 s: grace is 10 min
        domain_service.run_due(db, now=when, resolver=FakeResolver(Answer(subset, ttl=60)))
    assert setup["applied"] == [True]
    db.refresh(exact)
    assert exact.ipv4 == [a, b, c]


def test_an_address_not_seen_for_the_grace_window_goes(setup):
    db, exact = setup["db"], setup["exact"]
    domain_service.run_due(db, now=NOW, resolver=FakeResolver(Answer(["203.0.113.1", "203.0.113.2"], ttl=60)))
    later = NOW + timedelta(minutes=11)
    assert domain_service.run_due(db, now=later, resolver=FakeResolver(Answer(["203.0.113.2"], ttl=60))) == 1
    db.refresh(exact)
    assert exact.ipv4 == ["203.0.113.2"]


def test_at_most_32_addresses_ipv4_first(setup):
    db, exact = setup["db"], setup["exact"]
    many = [f"2001:db8::{i:x}" for i in range(10)] + [f"198.51.{i // 250}.{i % 250 + 1}" for i in range(40)]
    domain_service.run_due(db, now=NOW, resolver=FakeResolver(Answer(many, ttl=300)))
    db.refresh(exact)
    assert len(exact.ips) == 32
    assert all(":" not in ip for ip in exact.ips)
    assert exact.ips[0] == "198.51.0.1"


def test_failure_keeps_the_last_good_addresses_and_records_the_error(setup):
    db, exact = setup["db"], setup["exact"]
    exact.resolved_ips = json.dumps(["203.0.113.5"])
    exact.resolved_at = NOW - timedelta(hours=23)
    db.commit()
    resolver = FakeResolver(ResolveError("SERVFAIL: el DNS no contestó"))
    assert domain_service.run_due(db, now=NOW, resolver=resolver) == 0
    db.refresh(exact)
    assert exact.ips == ["203.0.113.5"]
    assert exact.last_error == "SERVFAIL: el DNS no contestó"
    assert exact.last_attempt_at == NOW
    assert exact.resolved_at == NOW - timedelta(hours=23)
    assert exact.next_resolve_at == NOW + timedelta(seconds=60)
    assert setup["applied"] == []


def test_failure_after_24_hours_drops_the_addresses_and_says_so(setup):
    db, exact = setup["db"], setup["exact"]
    exact.resolved_ips = json.dumps(["203.0.113.5"])
    exact.resolved_at = NOW - timedelta(hours=24, minutes=1)
    db.commit()
    assert domain_service.run_due(db, now=NOW, resolver=FakeResolver(ResolveError("NXDOMAIN"))) == 1
    db.refresh(exact)
    assert exact.ips == []
    assert exact.resolved_at is None
    assert exact.dropped == [{"ip": "203.0.113.5", "reason": "stale"}]
    assert exact.last_error == "NXDOMAIN"
    assert setup["applied"] == [True]


def test_success_clears_the_error(setup):
    db, exact = setup["db"], setup["exact"]
    exact.last_error = "NXDOMAIN"
    db.commit()
    domain_service.run_due(db, now=NOW, resolver=FakeResolver(Answer(["203.0.113.5"], ttl=300)))
    db.refresh(exact)
    assert exact.last_error is None


def test_an_unexpected_error_is_recorded_too(setup):
    db, exact = setup["db"], setup["exact"]
    domain_service.run_due(db, now=NOW, resolver=FakeResolver(OSError("network unreachable")))
    db.refresh(exact)
    assert "network unreachable" in exact.last_error


# ── What an answer may open ─────────────────────────────────────────────────

@pytest.mark.parametrize("ip, reason", [
    ("169.254.169.254", "link_local"),  # cloud metadata
    ("127.0.0.1", "loopback"),
    ("0.0.0.0", "unspecified"),
    ("224.0.0.1", "multicast"),
    ("240.0.0.1", "reserved"),
    ("255.255.255.255", "broadcast"),
    ("100.79.0.1", "hub"),  # the hub's VPN address
    ("100.79.3.4", "vpn"),  # another device's tunnel address
    ("10.10.10.5", "private_public_dns"),  # a private answer from the public DNS
    ("172.16.0.9", "private_public_dns"),
    ("100.64.0.9", "private_public_dns"),
    ("fd00::9", "private_public_dns"),
])
def test_dangerous_answers_are_dropped_and_reported(setup, ip, reason):
    db, exact = setup["db"], setup["exact"]
    domain_service.run_due(db, now=NOW, resolver=FakeResolver(Answer([ip, "203.0.113.5"], ttl=300)))
    db.refresh(exact)
    assert exact.ips == ["203.0.113.5"]
    assert exact.dropped == [{"ip": ip, "reason": reason}]


def test_the_endpoint_never_becomes_a_destination(setup):
    db, exact = setup["db"], setup["exact"]
    db.query(ServerConfig).update({"endpoint": "198.51.100.10"})
    db.commit()
    domain_service.run_due(db, now=NOW, resolver=FakeResolver(Answer(["198.51.100.10", "203.0.113.5"], ttl=300)))
    db.refresh(exact)
    assert exact.ips == ["203.0.113.5"]
    assert exact.dropped == [{"ip": "198.51.100.10", "reason": "endpoint"}]


def test_the_endpoint_name_is_resolved_and_kept_out(setup):
    db, exact = setup["db"], setup["exact"]
    db.query(ServerConfig).update({"endpoint": "vpn.empresa.com:51820"})
    db.commit()
    resolver = FakeResolver({"vpn.empresa.com": Answer(["198.51.100.10"], ttl=300),
                             "intranet.empresa.com": Answer(["198.51.100.10", "203.0.113.5"], ttl=300)})
    domain_service.run_due(db, now=NOW, resolver=resolver)
    db.refresh(exact)
    assert exact.ips == ["203.0.113.5"]
    assert exact.dropped == [{"ip": "198.51.100.10", "reason": "endpoint"}]


def test_an_answer_with_nothing_usable_is_an_error(setup):
    db, exact = setup["db"], setup["exact"]
    domain_service.run_due(db, now=NOW, resolver=FakeResolver(Answer(["169.254.169.254"], ttl=300)))
    db.refresh(exact)
    assert exact.ips == [] and "descartaron" in exact.last_error


def test_private_answers_count_when_the_organizations_dns_answered(setup):
    db, exact = setup["db"], setup["exact"]
    db.add(DnsForward(org_id=1, domain="empresa.com", servers="10.10.10.53"))
    db.commit()
    domain_service.run_due(db, now=NOW, resolver=FakeResolver(Answer(["10.10.10.5"], ttl=300)))
    db.refresh(exact)
    assert exact.ips == ["10.10.10.5"] and exact.dropped == []


def test_private_answers_from_public_dns_count_when_the_admin_trusts_them(setup):
    db, exact = setup["db"], setup["exact"]
    exact.trust_public_private = True
    db.commit()
    domain_service.run_due(db, now=NOW, resolver=FakeResolver(Answer(["10.10.10.5", "169.254.169.254"], ttl=300)))
    db.refresh(exact)
    assert exact.ips == ["10.10.10.5"]  # trust never covers metadata, loopback, the hub...
    assert exact.dropped == [{"ip": "169.254.169.254", "reason": "link_local"}]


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
    resolver = FakeResolver(Answer(["203.0.113.5"], ttl=300))
    domain_service.run_due(db, now=NOW, resolver=resolver)
    assert resolver.calls == [("intranet.empresa.com", ["9.9.9.9"])]


def test_hub_upstreams_fall_back_to_the_system_resolvers(setup, monkeypatch):
    db = setup["db"]
    db.query(ServerConfig).first().dns_upstream = None
    db.commit()
    from app import dns
    monkeypatch.setattr(dns, "system_upstreams", lambda path="/etc/resolv.conf": ["127.0.0.11", "100.79.0.1"])
    resolver = FakeResolver(Answer(["203.0.113.5"], ttl=300))
    domain_service.run_due(db, now=NOW, resolver=resolver)
    assert resolver.calls == [("intranet.empresa.com", ["127.0.0.11"])]  # never the hub's own listener


# ── Passes ──────────────────────────────────────────────────────────────────

def test_a_domain_deleted_while_resolving_does_not_undo_the_others(setup):
    db, res = setup["db"], setup["res"]
    from sqlalchemy import text
    second = IpGroupDomain(ip_group_id=res.id, name="b.empresa.com")
    third = IpGroupDomain(ip_group_id=res.id, name="c.empresa.com")
    db.add_all([second, third])
    db.commit()
    ids = {"intranet.empresa.com": setup["exact"].id, "b": second.id, "c": third.id}

    def resolver(name, servers):
        if name == "b.empresa.com":  # someone deletes it from the panel meanwhile
            db.execute(text("DELETE FROM ip_group_domains WHERE id = :i"), {"i": ids["b"]})
            db.commit()
        return Answer(["203.0.113.9"], ttl=300)

    assert domain_service.run_due(db, now=NOW, resolver=resolver, workers=1) == 2
    db.expire_all()
    assert db.get(IpGroupDomain, ids["b"]) is None
    assert db.get(IpGroupDomain, ids["intranet.empresa.com"]).ips == ["203.0.113.9"]
    assert db.get(IpGroupDomain, ids["c"]).ips == ["203.0.113.9"]


def test_a_pass_stops_at_its_time_budget(setup):
    db, res = setup["db"], setup["res"]
    db.add(IpGroupDomain(ip_group_id=res.id, name="b.empresa.com"))
    db.commit()
    import time as _time

    def slow(name, servers):
        _time.sleep(0.3)
        return Answer(["203.0.113.9"], ttl=300)

    domain_service.run_due(db, now=NOW, resolver=slow, budget=0.1, workers=1)
    rows = db.query(IpGroupDomain).filter(~IpGroupDomain.name.like("*.%")).all()
    assert sorted(bool(d.ips) for d in rows) == [False, True]  # the second one stays due
    assert [d.next_resolve_at for d in rows if not d.ips] == [None]


def test_parallel_resolution(setup):
    db, res = setup["db"], setup["res"]
    for i in range(10):
        db.add(IpGroupDomain(ip_group_id=res.id, name=f"h{i}.empresa.com"))
    db.commit()
    import time as _time
    start = _time.monotonic()

    def slow(name, servers):
        _time.sleep(0.2)
        return Answer(["203.0.113.9"], ttl=300)

    domain_service.run_due(db, now=NOW, resolver=slow, workers=8)
    assert _time.monotonic() - start < 1.5  # 11 lookups of 0.2 s in 8 threads, not 2.2 s
    assert all(d.ips for d in db.query(IpGroupDomain).filter(~IpGroupDomain.name.like("*.%")).all())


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
