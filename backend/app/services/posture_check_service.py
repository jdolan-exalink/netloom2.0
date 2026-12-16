"""Posture checks per rule: lookups shared by the checks API, policies and the access matrix."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.group import GroupNetworkAccess, PeerGroup, Policy
from app.models.network import Network
from app.models.peer import Peer
from app.models.posture_check import PostureCheck, group_network_access_posture_checks, policy_posture_checks
from app.services import posture_service


class PostureCheckError(ValueError):
    """Unknown check, a check of another organization, or checks on a deny rule."""


def resolve(db: Session, ids, org_id: int, action: str = "allow") -> list[PostureCheck]:
    """The checks named by ``ids``; every one must belong to the rule's organization, and only
    allow rules carry checks."""
    ids = sorted(set(ids or []))
    if not ids:
        return []
    if action != "allow":
        raise PostureCheckError("Las reglas que bloquean no llevan checks de postura")
    checks = db.query(PostureCheck).filter(PostureCheck.id.in_(ids), PostureCheck.org_id == org_id).all()
    if len(checks) != len(ids):
        raise PostureCheckError("Check de postura desconocido")
    return checks


def rules_using(db: Session, check_id: int) -> list[dict]:
    """The rules that require a check, described for the dashboard: ``[{kind, id, label}]``."""
    out = []
    pol_ids = [r[0] for r in db.query(policy_posture_checks.c.policy_id)
               .filter(policy_posture_checks.c.posture_check_id == check_id).all()]
    for p in db.query(Policy).filter(Policy.id.in_(pol_ids or [-1])).order_by(Policy.position, Policy.id).all():
        dest = p.dest_group_name or p.dest_ip_group_name or "?"
        out.append({"kind": "policy", "id": p.id, "label": f"{p.source_group_name} → {dest}"})
    cell_ids = [r[0] for r in db.query(group_network_access_posture_checks.c.access_id)
                .filter(group_network_access_posture_checks.c.posture_check_id == check_id).all()]
    rows = (db.query(GroupNetworkAccess, PeerGroup.name, Network.name)
            .join(PeerGroup, PeerGroup.id == GroupNetworkAccess.group_id)
            .join(Network, Network.id == GroupNetworkAccess.network_id)
            .filter(GroupNetworkAccess.id.in_(cell_ids or [-1])).order_by(PeerGroup.name, Network.name).all())
    for cell, group, network in rows:
        out.append({"kind": "access", "id": cell.id, "label": f"{group} → {network}"})
    return out


def rule_counts(db: Session) -> dict[int, int]:
    counts: dict[int, int] = {}
    for table in (policy_posture_checks, group_network_access_posture_checks):
        for (check_id,) in db.query(table.c.posture_check_id).all():
            counts[check_id] = counts.get(check_id, 0) + 1
    return counts


def failing_counts(db: Session, checks: list[PostureCheck]) -> dict[int, int]:
    """People's devices (posture applies) of each check's organization that do not pass it."""
    org_ids = {c.org_id for c in checks}
    if not org_ids:
        return {}
    peers = db.query(Peer).filter(Peer.peer_type == "roadwarrior", Peer.revoked_at.is_(None),
                                  Peer.org_id.in_(org_ids)).all()
    out = {c.id: 0 for c in checks}
    for peer in peers:
        if not posture_service.applies(peer):
            continue
        results = posture_service.check_results(peer)
        for c in checks:
            if c.org_id == peer.org_id and (results.get(str(c.id)) or {}).get("status") != posture_service.OK:
                out[c.id] += 1
    return out


def checks_by_org(db: Session) -> dict[int, list[PostureCheck]]:
    """Every check, by organization and name (load once for a list of devices)."""
    out: dict[int, list[PostureCheck]] = {}
    for c in db.query(PostureCheck).order_by(PostureCheck.name).all():
        out.setdefault(c.org_id, []).append(c)
    return out


def results_for(db: Session, peer, by_org: dict[int, list[PostureCheck]] | None = None) -> list[dict]:
    """What each check of the device's organization made of it: ``[{id, name, status, failures}]``.
    Empty for devices posture does not apply to. ``by_org``: preloaded ``checks_by_org``."""
    if db is None or not posture_service.applies(peer):
        return []
    if by_org is not None:
        checks = by_org.get(peer.org_id, [])
    else:
        checks = db.query(PostureCheck).filter(PostureCheck.org_id == peer.org_id).order_by(PostureCheck.name).all()
    results = posture_service.check_results(peer)
    out = []
    for c in checks:
        r = results.get(str(c.id)) or {}
        out.append({"id": c.id, "name": c.name, "status": r.get("status") or posture_service.UNKNOWN,
                    "failures": r.get("failures") or []})
    return out


def org_processes(db: Session, org_id: int, replace: tuple[int | None, dict | None] | None = None) -> set[tuple[str, str]]:
    """Every ``(platform, process)`` the checks of an organization ask for. ``replace``: ``(check id
    or None for a new one, its processes)`` to see what it would be after a change."""
    from app.services import posture_requirements as req
    out: set[tuple[str, str]] = set()
    for c in db.query(PostureCheck).filter(PostureCheck.org_id == org_id).all():
        if replace is not None and c.id == replace[0]:
            continue
        out.update((p, n) for p, names in req.processes(c).items() for n in names)
    if replace is not None and replace[1]:
        out.update((p, n) for p, names in replace[1].items() for n in names)
    return out


def check_process_budget(db: Session, org_id: int, check_id: int | None, processes: dict | None) -> None:
    """GET /config asks an app for at most MAX_REPORTED_PROCESSES processes: refuse a check that
    would take the organization over it (all platforms together)."""
    from app.services import posture_requirements as req
    names = {n for _, n in org_processes(db, org_id, (check_id, processes))}
    if len(names) > req.MAX_REPORTED_PROCESSES:
        raise PostureCheckError(f"Los checks de la organización piden {len(names)} procesos; el máximo es "
                                f"{req.MAX_REPORTED_PROCESSES}")


def notify_process_change(db: Session, org_id: int) -> None:
    """The processes an organization's apps must report changed: tell its devices to fetch
    GET /config again (client events; the heartbeat response carries them too)."""
    from app.services import client_events
    peers = db.query(Peer).filter(Peer.org_id == org_id, Peer.peer_type == "roadwarrior",
                                  Peer.revoked_at.is_(None)).all()
    for p in peers:
        client_events.emit(db, client_events.CONFIG_CHANGED, p.user_id, p.id, reason="posture_processes")
    db.commit()
