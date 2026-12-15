"""Flow logs: connections opened by VPN devices, recorded from conntrack events on the hub."""
import json
from datetime import datetime, timedelta

import pytest

from app.models.flow_log import FlowLog
from app.models.organization import Organization
from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.services import flow_log_service as fl
from app.services.flow_log_service import FlowRecorder, Resolver, parse_event, purge
from tests.test_overlays import _as, _user

NEW_TCP = ("[1734270000.5]\t    [NEW] tcp      6 120 SYN_SENT src=10.8.0.2 dst=10.10.10.5 sport=5555 dport=22 "
           "[UNREPLIED] src=10.10.10.5 dst=10.8.0.2 sport=22 dport=5555 id=3141592")
DESTROY_TCP = ("[1734270010.5]\t [DESTROY] tcp      6 src=10.8.0.2 dst=10.10.10.5 sport=5555 dport=22 packets=12 "
               "bytes=1500 src=10.10.10.5 dst=10.8.0.2 sport=22 dport=5555 packets=10 bytes=4000 [ASSURED] id=3141592")
DESTROY_ICMP = ("[DESTROY] icmp     1 src=10.8.0.2 dst=8.8.8.8 type=8 code=0 id=7 packets=1 bytes=84 "
                "src=8.8.8.8 dst=10.8.0.2 type=0 code=0 id=7 packets=1 bytes=84 id=99")


def _line(kind, ct_id, src="10.8.0.2", dst="10.10.10.5", dport=22, proto="udp"):
    counters = " packets=1 bytes=100" if kind == "DESTROY" else ""
    back = " packets=2 bytes=200" if kind == "DESTROY" else ""
    return (f"[1734270000.0] [{kind}] {proto} 17 src={src} dst={dst} sport=4000 dport={dport}{counters} "
            f"src={dst} dst={src} sport={dport} dport=4000{back} id={ct_id}")


# ── parse_event ──────────────────────────────────────────────────────────────

def test_parse_new_tcp():
    ev = parse_event(NEW_TCP)
    assert ev.kind == "NEW" and ev.ct_id == 3141592 and ev.protocol == "tcp"
    assert (ev.src, ev.dst, ev.sport, ev.dport) == ("10.8.0.2", "10.10.10.5", 5555, 22)
    assert ev.bytes_out is None and ev.bytes_in is None
    assert ev.at == datetime(2024, 12, 15, 13, 40, 0, 500000)


def test_parse_destroy_counters():
    ev = parse_event(DESTROY_TCP)
    assert ev.kind == "DESTROY"
    assert (ev.packets_out, ev.bytes_out, ev.packets_in, ev.bytes_in) == (12, 1500, 10, 4000)


def test_parse_icmp_uses_last_id():
    ev = parse_event(DESTROY_ICMP)
    assert ev.ct_id == 99 and ev.protocol == "icmp"
    assert ev.sport is None and ev.dport is None
    assert ev.at is None


@pytest.mark.parametrize("line", ["", "conntrack v1.4.7 (conntrack-tools): 3 flow events have been shown.",
                                  "[NEW] tcp src=x", "[NEW] tcp 6 src=10.0.0.1 dst=10.0.0.2 sport=1 dport=2"])
def test_parse_garbage_returns_none(line):
    assert parse_event(line) is None


# ── Resolver ─────────────────────────────────────────────────────────────────

@pytest.fixture
def net(db):
    db.add(ServerConfig(private_key="s", public_key="spub", listen_port=51820, address="10.8.0.1/24", endpoint="vpn"))
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.commit()
    laptop = Peer(name="laptop", peer_type="roadwarrior", private_key="k", public_key="k1",
                  assigned_ip="10.8.0.2/32", org_id=1, user_id=7)
    site = Peer(name="sitio", peer_type="branch_office", private_key="k", public_key="k2",
                assigned_ip="10.8.0.3/32", org_id=2, remote_subnets=json.dumps(["10.10.0.0/16"]))
    inside = Peer(name="dentro", peer_type="roadwarrior", private_key="k", public_key="k3",
                  assigned_ip="10.10.5.5/32", org_id=2)
    db.add_all([laptop, site, inside])
    db.commit()
    return dict(laptop=laptop, site=site, inside=inside)


def test_resolver_most_specific(db, net):
    r = Resolver(db)
    assert r.resolve("10.10.5.5").peer_id == net["inside"].id
    assert r.resolve("10.10.9.9").peer_id == net["site"].id
    ref = r.resolve("10.8.0.2")
    assert (ref.peer_id, ref.peer_name, ref.org_id, ref.user_id) == (net["laptop"].id, "laptop", 1, 7)
    assert r.resolve("1.2.3.4") is None
    assert r.resolve("not-an-ip") is None
    assert "10.8.0.1" in r.hub_ips


# ── FlowRecorder ─────────────────────────────────────────────────────────────

def _record(db, *lines, **kw):
    rec = FlowRecorder(**kw)
    for line in lines:
        rec.add(parse_event(line))
    rec.flush(db, Resolver(db))
    return rec


def test_recorder_new_then_destroy_one_row(db, net):
    _record(db, NEW_TCP, DESTROY_TCP)
    rows = db.query(FlowLog).all()
    assert len(rows) == 1
    row = rows[0]
    assert row.started_at == datetime(2024, 12, 15, 13, 40, 0, 500000)
    assert row.ended_at == datetime(2024, 12, 15, 13, 40, 10, 500000)
    assert (row.bytes_out, row.bytes_in, row.packets_out, row.packets_in) == (1500, 4000, 12, 10)
    assert (row.peer_id, row.peer_name, row.org_id, row.user_id) == (net["laptop"].id, "laptop", 1, 7)
    assert (row.protocol, row.src_ip, row.dst_ip, row.src_port, row.dst_port) == ("tcp", "10.8.0.2", "10.10.10.5", 5555, 22)


def test_recorder_new_and_destroy_in_separate_flushes(db, net):
    rec = FlowRecorder()
    rec.add(parse_event(NEW_TCP))
    rec.flush(db, Resolver(db))
    rec.add(parse_event(DESTROY_TCP))
    rec.flush(db, Resolver(db))
    rows = db.query(FlowLog).all()
    assert len(rows) == 1 and rows[0].bytes_in == 4000 and rows[0].ended_at is not None


def test_recorder_destroy_without_new(db, net):
    _record(db, DESTROY_TCP)
    row = db.query(FlowLog).one()
    assert row.started_at is None and row.ended_at is not None and row.bytes_out == 1500


def test_recorder_ignores_non_peer_source_and_hub_dns(db, net):
    _record(db,
            _line("NEW", 1, src="192.168.1.9"),
            _line("NEW", 2, dst="10.8.0.1", dport=53),
            _line("NEW", 3, dst="10.8.0.1", dport=443, proto="tcp"))
    rows = db.query(FlowLog).all()
    assert [(r.dst_ip, r.dst_port) for r in rows] == [("10.8.0.1", 443)]


def test_recorder_open_cap(db, net):
    _record(db, _line("NEW", 1), _line("NEW", 2), _line("NEW", 3), _line("DESTROY", 1), max_open=2)
    rows = db.query(FlowLog).order_by(FlowLog.id).all()
    assert len(rows) == 4
    assert rows[0].ended_at is None  # forgotten: stays open
    assert rows[3].started_at is None and rows[3].bytes_out == 100


def test_recorder_handles_none_and_bad_events(db, net):
    rec = FlowRecorder()
    rec.add(None)
    assert rec.flush(db, Resolver(db)) == 0


def test_purge(db, net):
    now = datetime(2026, 12, 15, 12, 0, 0)
    old = now - timedelta(days=10)
    db.add_all([
        FlowLog(org_id=1, protocol="tcp", src_ip="10.8.0.2", dst_ip="1.1.1.1", started_at=old, ended_at=old),
        FlowLog(org_id=1, protocol="tcp", src_ip="10.8.0.2", dst_ip="1.1.1.1", started_at=now - timedelta(days=1),
                ended_at=now - timedelta(days=1)),
        FlowLog(org_id=1, protocol="tcp", src_ip="10.8.0.2", dst_ip="1.1.1.1", started_at=old),
        FlowLog(org_id=1, protocol="tcp", src_ip="10.8.0.2", dst_ip="1.1.1.1", ended_at=old),
    ])
    db.commit()
    assert purge(db, 7, now=now) == 3
    assert db.query(FlowLog).count() == 1


def test_org_delete_removes_flow_logs(client, db):
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.add(FlowLog(org_id=2, protocol="tcp", src_ip="10.8.0.2", dst_ip="1.1.1.1"))
    db.add(FlowLog(org_id=1, protocol="tcp", src_ip="10.8.0.2", dst_ip="1.1.1.1"))
    db.commit()
    root = _user(db, "root")
    root.is_superadmin = True
    db.commit()
    _as(client, root)
    assert client.delete("/api/organizations/2").status_code in (200, 204)
    assert [r.org_id for r in db.query(FlowLog).all()] == [1]
