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
                       ad_enabled=True, ad_require_membership=True)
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
