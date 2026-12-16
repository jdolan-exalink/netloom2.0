"""Posture checks per rule: named requirements that individual allow rules require."""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.models.group import GroupNetworkAccess, PeerGroup, PeerGroupMember, Policy
from app.models.ip_group import IpGroup, IpGroupEntry
from app.models.network import Network
from app.models.peer import Peer
from app.models.posture_check import PostureCheck
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services import posture_service
from app.services.auth_service import create_access_token, hash_password
from app.services.policy_compiler import compile_access

NOW = datetime.now(timezone.utc).replace(tzinfo=None)
GOOD = {"os": "windows", "os_version": "10.0.22631", "disk_encrypted": True,
        "antivirus_enabled": True, "antivirus_up_to_date": True, "firewall_enabled": True}
PLANTA, VENTAS, WIKI = "192.168.207.0/24", "192.168.208.0/24", "192.168.209.0/24"


@pytest.fixture(autouse=True)
def no_wireguard(monkeypatch):
    from app.services import iptables_service, wg_service
    monkeypatch.setattr(wg_service, "apply_config", lambda *a, **k: None)
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: {})
    monkeypatch.setattr(iptables_service, "apply_iptables_rules", lambda *a, **k: None)


@pytest.fixture
def applied(monkeypatch):
    from app.services import sync_service
    calls = []
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda db: calls.append(1))
    return calls


def _peer(db, name, ip, key, report=None, **kw):
    p = Peer(name=name, peer_type=kw.pop("peer_type", "roadwarrior"), private_key="k", public_key=key,
             assigned_ip=ip, **kw)
    if report is not None:
        p.posture_report, p.posture_reported_at = json.dumps(report, sort_keys=True), NOW
    db.add(p)
    db.commit()
    return p


@pytest.fixture
def lab(db):
    """Soporte (ana, with a good report; beto, firewall off) may reach Planta through the matrix."""
    cfg = ServerConfig(private_key="s", public_key="spub", listen_port=51820, address="100.169.0.1/16",
                       endpoint="vpn.test", firewall_enabled=True)
    planta, ventas, wiki = Network(name="Planta", subnet=PLANTA), Network(name="Ventas", subnet=VENTAS), \
        Network(name="Wiki", subnet=WIKI)
    soporte = PeerGroup(name="Soporte")
    db.add_all([cfg, planta, ventas, wiki, soporte])
    db.commit()
    ana = _peer(db, "ana", "100.169.0.11/32", "ka", GOOD)
    beto = _peer(db, "beto", "100.169.0.12/32", "kb", {**GOOD, "firewall_enabled": False})
    for p in (ana, beto):
        db.add(PeerGroupMember(peer_id=p.id, group_id=soporte.id))
    cell = GroupNetworkAccess(group_id=soporte.id, network_id=planta.id, action="allow")
    fw = PostureCheck(name="Firewall", firewall=True)
    disk = PostureCheck(name="Disco", disk_encryption=True)
    db.add_all([cell, fw, disk])
    db.commit()
    return SimpleNamespace(cfg=cfg, planta=planta, ventas=ventas, wiki=wiki, soporte=soporte, ana=ana, beto=beto,
                           cell=cell, fw=fw, disk=disk)


def _refresh(db, *peers):
    posture_service.refresh(db, list(peers) or None, now=NOW, apply=False)


# --- Task 1: evaluation and stored results ----------------------------------------------------

def test_check_is_evaluated_with_the_global_rules():
    check = PostureCheck(id=7, name="x", firewall=True, min_os=json.dumps({"windows": "10.0.30000"}))
    out = posture_service.evaluate_checks([check], GOOD, NOW, NOW)
    assert out["7"]["status"] == "failing"
    assert [f["check"] for f in out["7"]["failures"]] == ["os_version"]
    assert posture_service.evaluate_checks([check], GOOD, NOW - timedelta(hours=25), NOW)["7"]["status"] == "unknown"


def test_refresh_stores_per_check_results(db, lab):
    _refresh(db)
    db.refresh(lab.beto)
    results = posture_service.check_results(lab.beto)
    assert results[str(lab.fw.id)]["status"] == "failing"
    assert results[str(lab.disk.id)]["status"] == "ok"
    assert posture_service.failed_checks(lab.beto, [lab.fw.id, lab.disk.id]) == [lab.fw.id]
    assert posture_service.failed_checks(lab.ana, [lab.fw.id, lab.disk.id]) == []


def test_missing_result_fails_and_exempt_passes(db, lab):
    assert posture_service.failed_checks(lab.ana, [lab.fw.id]) == [lab.fw.id]  # never evaluated
    lab.ana.posture_exempt = True
    db.commit()
    assert posture_service.failed_checks(lab.ana, [lab.fw.id]) == []


def test_refresh_reapplies_when_a_check_result_changes_even_in_warn_mode(db, lab, applied):
    assert lab.cfg.posture_mode == "warn"
    posture_service.refresh(db, now=NOW)
    assert applied == [1]
    posture_service.refresh(db, now=NOW)  # nothing changed
    assert applied == [1]
    lab.beto.posture_report = json.dumps(GOOD, sort_keys=True)
    db.commit()
    posture_service.refresh(db, [lab.beto], now=NOW)
    assert applied == [1, 1]
    from app.models.audit import AuditLog
    assert db.query(AuditLog).filter(AuditLog.action == "device.posture_checks_changed").count() >= 1


def test_checks_of_another_organization_are_not_evaluated(db, lab):
    from app.models.organization import Organization
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.flush()
    db.add(PostureCheck(name="Ajeno", firewall=True, org_id=2))
    db.commit()
    _refresh(db)
    db.refresh(lab.ana)
    assert set(posture_service.check_results(lab.ana)) == {str(lab.fw.id), str(lab.disk.id)}


def test_stale_report_fails_every_check(db, lab):
    lab.ana.posture_reported_at = NOW - timedelta(hours=30)
    db.commit()
    _refresh(db, lab.ana)
    assert posture_service.failed_checks(lab.ana, [lab.disk.id]) == [lab.disk.id]


# --- Task 2: compiler -------------------------------------------------------------------------

def test_matrix_allow_with_check_only_for_passing_devices(db, lab):
    lab.cell.posture_checks.append(lab.fw)
    db.commit()
    _refresh(db)
    assert PLANTA in compile_access(db, lab.ana.id).full
    access = compile_access(db, lab.beto.id)
    assert PLANTA not in access.full
    assert [(s.kind, s.rule_id, s.checks) for s in access.skipped] == [("access", lab.cell.id, ("Firewall",))]


def test_every_check_must_pass(db, lab):
    lab.cell.posture_checks.extend([lab.fw, lab.disk])
    lab.ana.posture_report = json.dumps({**GOOD, "disk_encrypted": False}, sort_keys=True)
    db.commit()
    _refresh(db)
    assert PLANTA not in compile_access(db, lab.ana.id).full


def test_another_allow_without_checks_still_opens(db, lab):
    otros = PeerGroup(name="Otros")
    db.add(otros)
    db.commit()
    db.add_all([PeerGroupMember(peer_id=lab.beto.id, group_id=otros.id),
                GroupNetworkAccess(group_id=otros.id, network_id=lab.planta.id, action="allow")])
    lab.cell.posture_checks.append(lab.fw)
    db.commit()
    _refresh(db)
    assert PLANTA in compile_access(db, lab.beto.id).full


def test_unknown_report_fails_and_exempt_or_site_passes(db, lab):
    lab.cell.posture_checks.append(lab.fw)
    db.commit()
    carla = _peer(db, "carla", "100.169.0.13/32", "kc")  # never reported
    sitio = _peer(db, "sitio", "100.169.0.14/32", "ks", peer_type="branch_office")
    for p in (carla, sitio):
        db.add(PeerGroupMember(peer_id=p.id, group_id=lab.soporte.id))
    db.commit()
    _refresh(db)
    assert PLANTA not in compile_access(db, carla.id).full
    assert PLANTA in compile_access(db, sitio.id).full
    carla.posture_exempt = True
    db.commit()
    assert PLANTA in compile_access(db, carla.id).full


def test_global_quarantine_still_wins(db, lab):
    lab.cfg.posture_mode, lab.cfg.posture_firewall = "enforce", True
    db.commit()
    _refresh(db)
    assert compile_access(db, lab.beto.id).full == set()  # no remediation networks
    assert PLANTA in compile_access(db, lab.ana.id).full


def test_policy_allow_to_group_and_resource_require_checks(db, lab):
    db.delete(lab.cell)
    dest = PeerGroup(name="Ventas")
    db.add(dest)
    sitio = _peer(db, "sitio", "100.169.0.20/32", "ks", peer_type="branch_office")
    lab.ventas.peer_id = sitio.id
    db.add(dest)
    db.commit()
    db.add(PeerGroupMember(peer_id=sitio.id, group_id=dest.id))
    res = IpGroup(name="Wiki", network_id=lab.wiki.id)
    db.add(res)
    db.commit()
    db.add(IpGroupEntry(ip_group_id=res.id, ip_address="192.168.209.10"))
    to_group = Policy(source_group_id=lab.soporte.id, dest_group_id=dest.id, direction="outbound", action="allow")
    to_res = Policy(source_group_id=lab.soporte.id, dest_ip_group_id=res.id, direction="outbound", action="allow")
    to_group.posture_checks.append(lab.fw)
    to_res.posture_checks.append(lab.fw)
    db.add_all([to_group, to_res])
    db.commit()
    _refresh(db)
    ana, beto = compile_access(db, lab.ana.id), compile_access(db, lab.beto.id)
    assert VENTAS in ana.full and "192.168.209.10/32" in ana.full
    assert VENTAS not in beto.full and "192.168.209.10/32" not in beto.full
    assert sorted(s.kind for s in beto.skipped) == ["policy", "policy"]
    assert any(s.covers("192.168.209.10", None) for s in beto.skipped)


def test_inbound_policy_checks_the_device_that_gains_access(db, lab):
    db.delete(lab.cell)
    owner_group = PeerGroup(name="Ventas")
    sitio = _peer(db, "sitio", "100.169.0.20/32", "ks", peer_type="branch_office")
    db.add(owner_group)
    db.commit()
    lab.ventas.peer_id = sitio.id
    db.add(PeerGroupMember(peer_id=sitio.id, group_id=owner_group.id))
    # inbound: dest (Soporte) may reach the source group's (Ventas) networks.
    pol = Policy(source_group_id=owner_group.id, dest_group_id=lab.soporte.id, direction="inbound", action="allow")
    pol.posture_checks.append(lab.fw)
    db.add(pol)
    db.commit()
    _refresh(db)
    assert VENTAS in compile_access(db, lab.ana.id).full
    assert VENTAS not in compile_access(db, lab.beto.id).full


def test_deny_still_wins_over_an_allow_that_passes(db, lab):
    lab.cell.posture_checks.append(lab.disk)
    blo = PeerGroup(name="Bloqueo")
    db.add(blo)
    db.commit()
    db.add_all([PeerGroupMember(peer_id=lab.ana.id, group_id=blo.id),
                GroupNetworkAccess(group_id=blo.id, network_id=lab.planta.id, action="deny")])
    db.commit()
    _refresh(db)
    assert PLANTA not in compile_access(db, lab.ana.id).full


def test_mesh_link_needs_the_check(db, lab):
    from app.services import mesh_service
    from app.services.wg_service import PeerStatus
    vpn = Network(name="VPN", subnet="100.169.0.0/16", network_type="vpn")
    db.add(vpn)
    lab.cfg.mesh_enabled = True
    db.commit()
    cell = GroupNetworkAccess(group_id=lab.soporte.id, network_id=vpn.id, action="allow")
    cell.posture_checks.append(lab.fw)
    db.add(cell)
    db.commit()
    _refresh(db)
    now = datetime.now(timezone.utc)
    for p, port in ((lab.ana, 51821), (lab.beto, 51822)):
        mesh_service.report_candidates(db, p, listen_port=port, local_endpoints=[f"192.168.1.{p.id}:{port}"], now=now)
    statuses = {k: PeerStatus(public_key=k, endpoint=f"203.0.113.{i}:4000{i}", last_handshake=1, rx_bytes=0,
                              tx_bytes=0, is_online=True) for i, k in enumerate(("ka", "kb"), 1)}
    # beto may not reach ana (fails the check) and older agents need both ways: no direct link.
    assert mesh_service.peers_for(db, lab.ana, statuses, now=now) == []
    lab.beto.posture_report = json.dumps(GOOD, sort_keys=True)
    db.commit()
    _refresh(db, lab.beto)
    assert [p.name for p in mesh_service.peers_for(db, lab.ana, statuses, now=now)] == ["beto"]
