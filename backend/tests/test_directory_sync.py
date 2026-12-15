"""Directory sync with Active Directory (docs/superpowers/specs/2026-12-15-sync-directorio-design.md)."""
import json
from datetime import datetime

import pytest

from app.models.group import ADGroupMapping, PeerGroup
from app.models.organization import Organization
from app.models.peer import Peer
from app.models.refresh_token import RefreshToken
from app.models.server_config import ServerConfig
from app.models.user import User
from app.models.user_group import UserGroup
from app.services import directory_sync_service as ds
from app.services import sync_service
from app.services.auth_service import NO_LOCAL_PASSWORD

NOW = datetime(2026, 12, 15, 12, 0, 0)
SOPORTE_DN = "CN=VPN-Soporte,OU=Grupos,DC=corp,DC=local"
VENTAS_DN = "CN=VPN-Ventas,OU=Grupos,DC=corp,DC=local"


@pytest.fixture
def env(db, monkeypatch):
    applied = []
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda db: applied.append(1))
    cfg = ServerConfig(private_key="k", public_key="p", listen_port=51820, address="100.169.0.1/16", endpoint="vpn",
                       ad_enabled=True, ad_require_membership=True, ad_server="dc.corp.local",
                       ad_base_dn="DC=corp,DC=local", ad_bind_dn="CORP\\svc-vpn")
    soporte, ventas = PeerGroup(name="Soporte"), PeerGroup(name="Ventas")
    db.add_all([cfg, soporte, ventas])
    db.commit()
    db.add_all([
        ADGroupMapping(ad_group_dn=SOPORTE_DN, ad_group_name="VPN-Soporte", netloom_group_id=soporte.id),
        ADGroupMapping(ad_group_dn=VENTAS_DN, ad_group_name="VPN-Ventas", netloom_group_id=ventas.id),
    ])
    db.commit()
    return type("Env", (), dict(cfg=cfg, soporte=soporte, ventas=ventas, applied=applied))


def du(username, *dns, disabled=False):
    return ds.DirectoryUser(username=username, disabled=disabled,
                            groups=[{"dn": d, "name": d.split(",")[0][3:]} for d in dns])


def _user(db, username, source="ad", **kw):
    u = User(username=username, password_hash=NO_LOCAL_PASSWORD, auth_source=source, **kw)
    db.add(u)
    db.commit()
    return u


def _groups(db, user):
    return {ug.group_id for ug in db.query(UserGroup).filter(UserGroup.user_id == user.id)}


def _people(n):
    return [du(f"p{i}", SOPORTE_DN) for i in range(n)]


def test_creates_new_people_with_their_groups(db, env):
    r = ds.reconcile(db, [du("ana", SOPORTE_DN, VENTAS_DN)], NOW)
    ana = db.query(User).filter(User.username == "ana").one()
    assert ana.auth_source == "ad" and ana.password_hash == NO_LOCAL_PASSWORD and ana.is_active
    assert _groups(db, ana) == {env.soporte.id, env.ventas.id}
    assert r.created == 1 and r.error is None and env.applied


def test_new_people_land_in_their_mapping_organization(db, env):
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.commit()
    g = PeerGroup(name="Otra-VPN", org_id=2)
    db.add(g)
    db.commit()
    db.add(ADGroupMapping(ad_group_dn="CN=Otra,DC=corp,DC=local", ad_group_name="Otra", netloom_group_id=g.id, org_id=2))
    db.commit()
    ds.reconcile(db, [du("beto", "CN=Otra,DC=corp,DC=local")] + _people(1), NOW)
    beto = db.query(User).filter(User.username == "beto").one()
    assert beto.org_id == 2 and _groups(db, beto) == {g.id}


def test_updates_the_groups_of_existing_people(db, env):
    ana = _user(db, "ana")
    db.add(UserGroup(user_id=ana.id, group_id=env.soporte.id))
    db.commit()
    r = ds.reconcile(db, [du("ana", VENTAS_DN)] + _people(2), NOW)
    assert _groups(db, ana) == {env.ventas.id} and r.updated == 1


def test_disabled_in_ad_is_disabled_with_devices_and_sessions(db, env):
    ana = _user(db, "ana")
    laptop = Peer(name="ana-laptop", peer_type="roadwarrior", private_key="k", public_key="L=",
                  assigned_ip="100.169.0.12/32", user_id=ana.id)
    db.add_all([laptop, RefreshToken(user_id=ana.id, token_hash="h", expires_at=datetime(2030, 1, 1))])
    db.commit()
    r = ds.reconcile(db, [du("ana", SOPORTE_DN, disabled=True)] + _people(3), NOW)
    db.refresh(ana)
    db.refresh(laptop)
    assert not ana.is_active and ana.disabled_by_sync and r.disabled == 1
    assert not laptop.is_enabled and laptop.disabled_with_owner
    assert db.query(RefreshToken).filter(RefreshToken.user_id == ana.id, RefreshToken.revoked_at.is_(None)).count() == 0


def test_out_of_every_mapped_group(db, env):
    ana = _user(db, "ana")
    db.add(UserGroup(user_id=ana.id, group_id=env.soporte.id))
    db.commit()
    ds.reconcile(db, _people(3), NOW)
    db.refresh(ana)
    assert _groups(db, ana) == set() and not ana.is_active  # membership required
    bea = _user(db, "bea")
    env.cfg.ad_require_membership = False
    db.commit()
    ds.reconcile(db, _people(3), NOW)
    db.refresh(bea)
    assert bea.is_active  # not required: only loses the groups


def test_reenables_only_people_the_sync_disabled(db, env):
    ana = _user(db, "ana", is_active=False, disabled_by_sync=True)
    caro = _user(db, "caro", is_active=False)  # an admin disabled her by hand
    laptop = Peer(name="ana-laptop", peer_type="roadwarrior", private_key="k", public_key="L=",
                  assigned_ip="100.169.0.12/32", user_id=ana.id, is_enabled=False, disabled_with_owner=True)
    db.add(laptop)
    db.commit()
    r = ds.reconcile(db, [du("ana", SOPORTE_DN), du("caro", SOPORTE_DN)] + _people(2), NOW)
    db.refresh(ana)
    db.refresh(caro)
    db.refresh(laptop)
    assert ana.is_active and not ana.disabled_by_sync and laptop.is_enabled and r.enabled == 1
    assert not caro.is_active


def test_never_touches_local_accounts_superadmins_or_admin(db, env):
    local = User(username="ana", password_hash="hash", auth_source="local")
    boss = _user(db, "jefe", is_superadmin=True, is_admin=True)
    admin = _user(db, "admin", is_admin=True)
    db.add(local)
    db.commit()
    ds.reconcile(db, [du("ana", SOPORTE_DN, disabled=True)] + _people(6), NOW)
    for u in (local, boss, admin):
        db.refresh(u)
        assert u.is_active
    assert local.auth_source == "local" and local.password_hash == "hash" and _groups(db, local) == set()


def test_brake_when_the_directory_answers_nobody(db, env):
    ana = _user(db, "ana")
    r = ds.reconcile(db, [], NOW)
    db.refresh(ana)
    assert ana.is_active and r.error and "nadie" in r.error and env.applied == []


def test_brake_when_more_than_half_would_be_disabled(db, env):
    for i in range(6):
        _user(db, f"p{i}")
    r = ds.reconcile(db, _people(2), NOW)  # 4 of 6 would go
    assert r.error and "mitad" in r.error
    assert db.query(User).filter(User.is_active == False).count() == 0  # noqa: E712


# ── Task 2: LDAP, run, API ───────────────────────────────────────────────────
from datetime import timedelta  # noqa: E402

from app.services import alert_service  # noqa: E402
from tests.test_overlays import _as, _user as _panel_user  # noqa: E402


class FakeConn:
    """ldap3 connection stand-in: paged_search answers per group DN in the filter."""

    def __init__(self, members):
        self.members, self.filters = members, []
        self.extend = type("E", (), {"standard": type("S", (), {"paged_search": self.paged_search})()})()

    def paged_search(self, search_base, search_filter, attributes=None, paged_size=500, generator=False):
        self.filters.append(search_filter)
        for dn, rows in self.members.items():
            if dn.replace("=", "\\3d").replace(",", "\\2c") in search_filter or dn in search_filter:
                return [{"type": "searchResEntry", "attributes": r} for r in rows]
        return []

    def unbind(self):
        pass


def test_fetch_ad_reads_nested_members_and_disabled_accounts(db, env):
    conn = FakeConn({
        SOPORTE_DN: [{"sAMAccountName": "Ana", "userAccountControl": 512},
                     {"sAMAccountName": "beto", "userAccountControl": 514}],
        VENTAS_DN: [{"sAMAccountName": "ana", "userAccountControl": 512}],
    })
    people = {p.username: p for p in ds.fetch_ad(db, connect=lambda config: conn)}
    assert set(people) == {"ana", "beto"}
    assert {g["dn"] for g in people["ana"].groups} == {SOPORTE_DN, VENTAS_DN}
    assert people["beto"].disabled and not people["ana"].disabled
    assert all("1.2.840.113556.1.4.1941" in f for f in conn.filters)  # nested groups


def test_run_stores_the_result_and_audits(db, env):
    r = ds.run(db, NOW, fetch=lambda db: [du("ana", SOPORTE_DN)])
    db.refresh(env.cfg)
    assert r.created == 1 and env.cfg.ad_sync_last_at == NOW
    assert json.loads(env.cfg.ad_sync_last_result)["created"] == 1


def test_a_directory_error_is_stored_and_alerts(db, env):
    def boom(db):
        raise RuntimeError("Cannot connect to AD server")
    env.cfg.ad_sync_enabled = True
    db.commit()
    r = ds.run(db, NOW, fetch=boom)
    assert r.error and "Cannot connect" in r.error
    state = alert_service.SystemState(now=NOW, directory_sync_error=ds.last_error(db))
    keys = [a.key for a in alert_service.evaluate(state)]
    assert "directory_sync_failed" in keys


def test_run_if_due_respects_the_interval(db, env):
    calls = []
    fetch = lambda db: calls.append(1) or [du("ana", SOPORTE_DN)]  # noqa: E731
    assert ds.run_if_due(db, NOW, fetch=fetch) is None  # off
    env.cfg.ad_sync_enabled, env.cfg.ad_sync_interval_minutes = True, 30
    db.commit()
    assert ds.run_if_due(db, NOW, fetch=fetch) is not None
    assert ds.run_if_due(db, NOW + timedelta(minutes=29), fetch=fetch) is None
    assert ds.run_if_due(db, NOW + timedelta(minutes=30), fetch=fetch) is not None
    assert len(calls) == 2


def test_api_settings_and_run_now(client, db, env, monkeypatch):
    admin = _panel_user(db, "root")
    _as(client, admin)
    monkeypatch.setattr(ds, "fetch_ad", lambda db, connect=None: [du("ana", SOPORTE_DN)])
    body = client.get("/api/system/directory-sync").json()
    assert body["enabled"] is False and body["interval_minutes"] == 60 and body["last_result"] is None
    r = client.put("/api/system/directory-sync", json={"enabled": True, "interval_minutes": 15})
    assert r.status_code == 200 and r.json()["enabled"] is True and r.json()["interval_minutes"] == 15
    assert client.put("/api/system/directory-sync", json={"interval_minutes": 5}).status_code == 422
    r = client.post("/api/system/directory-sync/run")
    assert r.status_code == 200, r.text
    assert r.json()["created"] == 1 and client.get("/api/system/directory-sync").json()["last_result"]["created"] == 1


def test_run_now_needs_ad_enabled(client, db, env):
    admin = _panel_user(db, "root")
    _as(client, admin)
    env.cfg.ad_enabled = False
    db.commit()
    assert client.post("/api/system/directory-sync/run").status_code == 409
