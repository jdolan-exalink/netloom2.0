"""Tenancy gaps (docs/MULTITENANT.md): AD/SSO sign-ins land in the right organization,
enrollment keys choose the VPN network, and superadmins move people/devices between
organizations. Plus the a21b0c1d2e3f migration."""
import pytest
from sqlalchemy import text

from app.models.api_token import ApiToken
from app.models.audit import AuditLog
from app.models.enrollment_key import EnrollmentKey
from app.models.group import ADGroupMapping, PeerGroup, PeerGroupMember
from app.models.network import Network
from app.models.organization import DEFAULT_ORG_ID, Organization
from app.models.overlay import Overlay
from app.models.peer import Peer, PeerNetworkAccess
from app.models.server_config import ServerConfig
from app.models.user import User, UserNetworkAccess
from app.models.user_group import UserGroup
from app.services import ad_mapping_service, ad_service, identity
from app.services.auth_service import create_access_token, hash_password
from app.services.tenancy import ORG_HEADER
from tests.test_roles_mfa_oidc import _configure, _round_trip, idp  # noqa: F401  (fixture)


@pytest.fixture(autouse=True)
def no_wireguard(monkeypatch):
    from app.services import sync_service, wg_service
    monkeypatch.setattr(wg_service, "apply_config", lambda *a, **k: None)
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: {})
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda *a, **k: None)


@pytest.fixture
def server(db):
    cfg = ServerConfig(private_key="k", public_key="p", listen_port=51820, address="100.169.0.1/16",
                       endpoint="vpn.test")
    db.add(cfg)
    db.commit()
    return cfg


def _login(client, user):
    client.cookies.set("netloom_token", create_access_token(user.id))
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"
    client.headers.pop(ORG_HEADER, None)


def _user(db, name, org_id=DEFAULT_ORG_ID, superadmin=False, is_admin=True, role="admin", **kw):
    u = User(username=name, password_hash=hash_password("secret123"), is_admin=is_admin, role=role,
             must_change_password=False, org_id=org_id, is_superadmin=superadmin, **kw)
    db.add(u)
    db.commit()
    return u


def _org(db, name, domains=None):
    o = Organization(name=name, slug=name.lower(), email_domains=domains)
    db.add(o)
    db.commit()
    return o


def _group(db, name, org_id):
    g = PeerGroup(name=name, org_id=org_id)
    db.add(g)
    db.commit()
    return g


def _overlay(db, name, subnet, iface, port, org_id, enabled=True):
    ov = Overlay(name=name, interface_name=iface, subnet=subnet, address=subnet.replace("0/24", "1/24"),
                 listen_port=port, private_key="k", public_key=f"pub-{iface}", org_id=org_id, enabled=enabled)
    db.add(ov)
    db.commit()
    return ov


@pytest.fixture
def orgs(db):
    return dict(acme=_org(db, "Acme").id, beta=_org(db, "Beta").id)


@pytest.fixture
def world(client, db, server, orgs):
    return dict(orgs, root=_user(db, "root", superadmin=True))


# ── AD: mappings choose the organization ──────────────────────────────────────

def _ad(monkeypatch, db, groups, require=True):
    cfg = db.query(ServerConfig).first()
    cfg.ad_enabled = True
    cfg.ad_require_membership = require
    db.commit()
    monkeypatch.setattr(ad_service, "authenticate_ad",
                        lambda db, u, p: {"username": u.split("\\")[-1].lower(), "user_dn": "cn=x",
                                          "ad_groups": groups})


def test_mapping_org_rule_lowest_id_wins(db, world):
    ga = _group(db, "Ventas", world["acme"])
    gb = _group(db, "Ventas", world["beta"])
    gd = _group(db, "Todos", DEFAULT_ORG_ID)
    m_default = ADGroupMapping(ad_group_dn="cn=all", ad_group_name="all", netloom_group_id=gd.id)
    m_beta = ADGroupMapping(ad_group_dn="cn=b", ad_group_name="b", netloom_group_id=gb.id, org_id=world["beta"])
    m_acme = ADGroupMapping(ad_group_dn="cn=a", ad_group_name="a", netloom_group_id=ga.id, org_id=world["acme"])
    db.add_all([m_default, m_beta, m_acme])
    db.commit()
    groups = [{"dn": "cn=a", "name": "a"}, {"dn": "cn=b", "name": "b"}, {"dn": "cn=all", "name": "all"}]
    matched = ad_mapping_service.matching_mappings(db, groups)
    assert ad_mapping_service.org_for_mappings(matched) == world["beta"]  # lowest id with an org
    assert ad_mapping_service.org_for_mappings([m_default]) == DEFAULT_ORG_ID
    assert ad_mapping_service.org_for_mappings([]) == DEFAULT_ORG_ID
    assert [g.id for g in ad_mapping_service.groups_for_mappings(db, matched, world["beta"])] == [gb.id]
    # disabled mappings do not count
    m_beta.enabled = False
    db.commit()
    assert ad_mapping_service.org_for_mappings(ad_mapping_service.matching_mappings(db, groups)) == world["acme"]


def test_client_ad_login_provisions_into_the_mapped_org(client, db, world, monkeypatch):
    gb = _group(db, "Soporte", world["beta"])
    db.add(ADGroupMapping(ad_group_dn="cn=sop", ad_group_name="sop", netloom_group_id=gb.id, org_id=world["beta"]))
    db.commit()
    _ad(monkeypatch, db, [{"dn": "cn=sop", "name": "sop"}])
    r = client.post("/api/v1/client/login", json={"username": "CORP\\Lucia", "password": "x"})
    assert r.status_code == 200, r.text
    lucia = db.query(User).filter(User.username == "lucia").one()
    assert lucia.org_id == world["beta"] and lucia.auth_source == "ad"
    assert {ug.group_id for ug in db.query(UserGroup).filter(UserGroup.user_id == lucia.id)} == {gb.id}
    peer = db.get(Peer, r.json()["device_id"])
    assert peer.org_id == world["beta"] and peer.user_id == lucia.id


def test_existing_ad_user_keeps_its_org_and_only_gets_its_orgs_groups(client, db, world, monkeypatch):
    gb = _group(db, "Soporte", world["beta"])
    gd = _group(db, "Planta", DEFAULT_ORG_ID)
    db.add_all([ADGroupMapping(ad_group_dn="cn=sop", ad_group_name="sop", netloom_group_id=gb.id, org_id=world["beta"]),
                ADGroupMapping(ad_group_dn="cn=pl", ad_group_name="pl", netloom_group_id=gd.id)])
    db.commit()
    old = _user(db, "pedro", is_admin=False, auth_source="ad")
    _ad(monkeypatch, db, [{"dn": "cn=sop", "name": "sop"}, {"dn": "cn=pl", "name": "pl"}])
    assert client.post("/api/v1/client/login", json={"username": "pedro", "password": "x"}).status_code == 200
    db.refresh(old)
    assert old.org_id == DEFAULT_ORG_ID
    assert {ug.group_id for ug in db.query(UserGroup).filter(UserGroup.user_id == old.id)} == {gd.id}


def test_dashboard_ad_login_creates_account_in_mapped_org_and_default_without_org(client, db, world, monkeypatch):
    ga = _group(db, "Ops", world["acme"])
    db.add(ADGroupMapping(ad_group_dn="cn=ops", ad_group_name="ops", netloom_group_id=ga.id, org_id=world["acme"]))
    db.commit()
    _ad(monkeypatch, db, [{"dn": "cn=ops", "name": "ops"}])
    # not a dashboard admin yet (unchanged behavior), but the account lands in Acme
    assert client.post("/api/auth/login", json={"username": "marta", "password": "x"}).status_code == 403
    assert db.query(User).filter(User.username == "marta").one().org_id == world["acme"]

    gd = _group(db, "Legacy", DEFAULT_ORG_ID)
    db.add(ADGroupMapping(ad_group_dn="cn=leg", ad_group_name="leg", netloom_group_id=gd.id))
    db.commit()
    _ad(monkeypatch, db, [{"dn": "cn=leg", "name": "leg"}])
    client.post("/api/auth/login", json={"username": "tomas", "password": "x"})
    assert db.query(User).filter(User.username == "tomas").one().org_id == DEFAULT_ORG_ID


def test_mapping_api_validates_org_and_group(client, db, world):
    _login(client, world["root"])
    ga = _group(db, "Ops", world["acme"])
    gd = _group(db, "Planta", DEFAULT_ORG_ID)
    base = {"ad_group_dn": "cn=ops", "ad_group_name": "ops"}
    # the group must belong to the mapping's organization (None = Default)
    assert client.post("/api/system/ad/group-mappings", json={**base, "netloom_group_id": ga.id}).status_code == 422
    assert client.post("/api/system/ad/group-mappings",
                       json={**base, "netloom_group_id": gd.id, "org_id": world["acme"]}).status_code == 422
    assert client.post("/api/system/ad/group-mappings",
                       json={**base, "netloom_group_id": ga.id, "org_id": 999}).status_code == 422
    r = client.post("/api/system/ad/group-mappings", json={**base, "netloom_group_id": ga.id, "org_id": world["acme"]})
    assert r.status_code == 200, r.text
    assert r.json()["org_id"] == world["acme"] and r.json()["org_name"] == "Acme"
    mid = r.json()["id"]
    # back to Default needs a Default group
    assert client.patch(f"/api/system/ad/group-mappings/{mid}", json={"org_id": None}).status_code == 422
    r = client.patch(f"/api/system/ad/group-mappings/{mid}", json={"org_id": None, "netloom_group_id": gd.id})
    assert r.status_code == 200 and r.json()["org_id"] is None
    assert client.patch(f"/api/system/ad/group-mappings/{mid}", json={"priority": 5}).json()["org_id"] is None
    assert [m["org_id"] for m in client.get("/api/system/ad/group-mappings").json()] == [None]
    # organization admins never reach the AD settings
    _login(client, _user(db, "admin-a", world["acme"]))
    assert client.get("/api/system/ad/group-mappings").status_code == 403


# ── SSO: email domains choose the organization ────────────────────────────────

def test_parse_domains():
    assert identity.parse_domains(" Corp.COM, @b.org ;corp.com\nx.co.uk ") == ["corp.com", "b.org", "x.co.uk"]
    assert identity.parse_domains("") == [] and identity.parse_domains(None) == []
    for bad in ("nodot", "a..b.com", "-a.com", "a.c", "ex ample.com/x", "a@b.com"):
        with pytest.raises(ValueError):
            identity.parse_domains(bad)


def test_org_email_domains_api(client, db, world):
    _login(client, world["root"])
    r = client.patch(f"/api/organizations/{world['acme']}", json={"email_domains": "Acme.com, @acme.io"})
    assert r.status_code == 200, r.text
    assert r.json()["email_domains"] == "acme.com,acme.io"
    # unique across organizations
    r = client.patch(f"/api/organizations/{world['beta']}", json={"email_domains": "beta.com, ACME.com"})
    assert r.status_code == 409 and "acme.com" in r.json()["detail"]
    assert client.post("/api/organizations", json={"name": "Gamma", "email_domains": "acme.io"}).status_code == 409
    assert client.post("/api/organizations", json={"name": "Gamma", "email_domains": "not a domain"}).status_code == 422
    r = client.post("/api/organizations", json={"name": "Gamma", "email_domains": "gamma.net"})
    assert r.status_code == 201 and r.json()["email_domains"] == "gamma.net"
    # the same org may keep its own domains; clearing works
    assert client.patch(f"/api/organizations/{world['acme']}", json={"email_domains": "acme.com"}).status_code == 200
    r = client.patch(f"/api/organizations/{world['acme']}", json={"email_domains": ""})
    assert r.status_code == 200 and r.json()["email_domains"] is None
    gamma = db.query(Organization).filter(Organization.name == "Gamma").one()
    assert identity.org_for_email(db, "x@GAMMA.net") == gamma.id
    assert identity.org_for_email(db, "x@sub.gamma.net") is None  # exact match only


def test_sso_creates_viewer_account_in_the_domain_org(client, db, idp, orgs):  # noqa: F811
    state, claims = idp
    _configure(client, db)
    acme = db.get(Organization, orgs["acme"])
    acme.email_domains = "corp.com"
    db.commit()
    claims["email"] = "Nueva@Corp.com"
    r = _round_trip(client, state)
    assert r.status_code == 303 and r.headers["location"] == "/", r.headers["location"]
    nueva = db.query(User).filter(User.email == "nueva@corp.com").one()
    assert nueva.org_id == orgs["acme"] and nueva.role == "viewer" and nueva.is_admin
    assert not nueva.is_superadmin and nueva.auth_source == "oidc" and nueva.oidc_subject.endswith("|abc")
    assert db.query(AuditLog).filter(AuditLog.action == "auth.sso_provisioned").count() == 1
    # the next sign-in matches the same account
    client.cookies.clear()
    assert _round_trip(client, state).headers["location"] == "/"
    assert db.query(User).filter(User.email == "nueva@corp.com").count() == 1


def test_sso_keeps_existing_accounts_in_their_org(client, db, idp, orgs):  # noqa: F811
    state, claims = idp
    _configure(client, db)
    db.get(Organization, orgs["acme"]).email_domains = "corp.com"
    db.commit()
    beta_admin = _user(db, "bea", orgs["beta"], email="bea@corp.com")
    claims["email"] = "bea@corp.com"
    assert _round_trip(client, state).headers["location"] == "/"
    db.refresh(beta_admin)
    assert beta_admin.org_id == orgs["beta"] and beta_admin.role == "admin"


def test_sso_refuses_unverified_or_unmapped_emails(client, db, idp, orgs):  # noqa: F811
    state, claims = idp
    _configure(client, db)
    db.get(Organization, orgs["acme"]).email_domains = "corp.com"
    db.commit()
    claims["email"] = "otro@corp.com"
    claims["email_verified"] = False
    assert "sso_error" in _round_trip(client, state).headers["location"]
    claims.pop("email_verified")  # missing claim: not trusted for creating accounts
    client.cookies.clear()
    assert "sso_error" in _round_trip(client, state).headers["location"]
    claims["email_verified"] = True
    claims["email"] = "otro@elsewhere.com"
    client.cookies.clear()
    assert "sso_error" in _round_trip(client, state).headers["location"]
    assert db.query(User).filter(User.username == "otro").count() == 0


# ── Enrollment keys choose the overlay ────────────────────────────────────────

def test_enrollment_key_overlay_validation_and_enroll(client, db, world):
    admin_b = _user(db, "admin-b", world["beta"])
    ov_b = _overlay(db, "beta-net", "10.70.0.0/24", "wg1", 51821, world["beta"])
    ov_a = _overlay(db, "acme-net", "10.71.0.0/24", "wg2", 51822, world["acme"])
    ov_off = _overlay(db, "beta-off", "10.72.0.0/24", "wg3", 51823, world["beta"], enabled=False)
    _login(client, admin_b)
    assert client.post("/api/enrollment-keys", json={"name": "x", "overlay_id": ov_a.id}).status_code == 422
    assert client.post("/api/enrollment-keys", json={"name": "x", "overlay_id": ov_off.id}).status_code == 422
    assert client.post("/api/enrollment-keys", json={"name": "x", "overlay_id": 999}).status_code == 422
    r = client.post("/api/enrollment-keys", json={"name": "srv", "overlay_id": ov_b.id, "reusable": True})
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["overlay_id"] == ov_b.id and created["overlay_name"] == "beta-net"
    assert client.get("/api/enrollment-keys").json()[0]["overlay_name"] == "beta-net"

    r = client.post("/api/v1/client/enroll", json={"key": created["key"], "hostname": "web-01", "os": "linux"})
    assert r.status_code == 201, r.text
    peer = db.get(Peer, r.json()["device_id"])
    assert peer.overlay_id == ov_b.id and peer.org_id == world["beta"]
    assert peer.assigned_ip.startswith("10.70.0.")

    # a key without overlay keeps enrolling into wg0
    plain = client.post("/api/enrollment-keys", json={"name": "plain"}).json()
    assert plain["overlay_id"] is None
    r = client.post("/api/v1/client/enroll", json={"key": plain["key"], "hostname": "web-02"})
    assert db.get(Peer, r.json()["device_id"]).overlay_id is None

    # disabled since the key was made: refused, the use is not spent
    ov_b.enabled = False
    db.commit()
    r = client.post("/api/v1/client/enroll", json={"key": created["key"], "hostname": "web-03"})
    assert r.status_code == 401 and "red VPN" in r.json()["detail"]
    assert db.get(EnrollmentKey, created["id"]).uses == 1


def test_deleting_the_overlay_revokes_its_keys(client, db, world):
    from app.services import enrollment_service
    from app.schemas.enrollment import EnrollmentKeyCreate

    ov = _overlay(db, "tmp-net", "10.73.0.0/24", "wg4", 51824, DEFAULT_ORG_ID)
    key, raw = enrollment_service.create_key(db, EnrollmentKeyCreate(name="k", overlay_id=ov.id), None)
    other, _ = enrollment_service.create_key(db, EnrollmentKeyCreate(name="k2"), None)
    db.delete(ov)
    db.commit()
    db.refresh(key)
    db.refresh(other)
    assert key.revoked_at is not None and other.revoked_at is None
    with pytest.raises(enrollment_service.EnrollmentError):
        enrollment_service.consume(db, raw, "h")


# ── Move between organizations ────────────────────────────────────────────────

@pytest.fixture
def people(client, db, world):
    """Ana (Default) with a laptop in groups/LAN grants of Default; an unowned site-less device."""
    _login(client, world["root"])
    lan = Network(name="LAN-D", subnet="10.9.0.0/24", network_type="lan", org_id=DEFAULT_ORG_ID)
    db.add(lan)
    soporte = _group(db, "Soporte", DEFAULT_ORG_ID)
    ana = _user(db, "ana", is_admin=False)
    db.add(UserGroup(user_id=ana.id, group_id=soporte.id))
    db.add(UserNetworkAccess(user_id=ana.id, network_id=lan.id))
    db.add(ApiToken(user_id=ana.id, name="t", prefix="p", token_hash="h"))
    db.commit()
    r = client.post("/api/peers/roadwarrior", json={"name": "ana-laptop", "device_type": "laptop"})
    assert r.status_code == 201, r.text
    laptop = db.get(Peer, r.json()["id"])
    laptop.user_id = ana.id
    laptop.network_id = lan.id
    db.add(PeerGroupMember(peer_id=laptop.id, group_id=soporte.id))
    db.add(PeerNetworkAccess(peer_id=laptop.id, network_id=lan.id))
    db.commit()
    r = client.post("/api/peers/roadwarrior", json={"name": "printer", "device_type": "server"})
    printer = db.get(Peer, r.json()["id"])
    return dict(world, ana=ana, laptop=laptop, printer=printer, lan=lan, soporte=soporte)


def test_move_user_moves_its_peers_and_drops_old_memberships(client, db, people):
    w = people
    r = client.post(f"/api/v1/users/{w['ana'].id}/move-org", json={"org_id": w["beta"]})
    assert r.status_code == 200, r.text
    assert r.json()["org_id"] == w["beta"]
    db.expire_all()
    ana, laptop = db.get(User, w["ana"].id), db.get(Peer, w["laptop"].id)
    assert ana.org_id == w["beta"] and laptop.org_id == w["beta"]
    groups = {db.get(PeerGroup, ug.group_id) for ug in db.query(UserGroup).filter(UserGroup.user_id == ana.id)}
    assert {(g.name, g.org_id) for g in groups} == {("All", w["beta"])}
    assert db.query(UserNetworkAccess).filter(UserNetworkAccess.user_id == ana.id).count() == 0
    assert db.query(PeerGroupMember).filter(PeerGroupMember.peer_id == laptop.id).count() == 0
    assert db.query(PeerNetworkAccess).filter(PeerNetworkAccess.peer_id == laptop.id).count() == 0
    assert laptop.network_id is None
    assert [t.org_id for t in db.query(ApiToken).filter(ApiToken.user_id == ana.id)] == [w["beta"]]
    log = db.query(AuditLog).filter(AuditLog.action == "user.move_org").one()
    assert log.org_id == w["beta"] and log.target_id == ana.id
    # a Beta admin now sees Ana and her laptop, an Acme admin does not
    _login(client, _user(db, "admin-b", w["beta"]))
    assert client.get(f"/api/peers/{laptop.id}").status_code == 200
    _login(client, _user(db, "admin-a", w["acme"]))
    assert client.get(f"/api/peers/{laptop.id}").status_code == 404


def test_move_unowned_peer_joins_target_all_group(client, db, people):
    w = people
    r = client.post(f"/api/peers/{w['printer'].id}/move-org", json={"org_id": w["acme"]})
    assert r.status_code == 200, r.text
    db.expire_all()
    printer = db.get(Peer, w["printer"].id)
    assert printer.org_id == w["acme"]
    groups = [db.get(PeerGroup, m.group_id) for m in db.query(PeerGroupMember).filter(PeerGroupMember.peer_id == printer.id)]
    assert [(g.name, g.org_id) for g in groups] == [("All", w["acme"])]
    assert db.query(AuditLog).filter(AuditLog.action == "peer.move_org").count() == 1


def test_owned_peer_must_move_with_its_person(client, db, people):
    r = client.post(f"/api/peers/{people['laptop'].id}/move-org", json={"org_id": people["beta"]})
    assert r.status_code == 409 and "ana" in r.json()["detail"]


def test_machine_identity_moves_with_its_device(client, db, people):
    from app.services import enrollment_service
    from app.schemas.enrollment import EnrollmentKeyCreate

    _key, raw = enrollment_service.create_key(db, EnrollmentKeyCreate(name="k"), None)
    machine, peer = enrollment_service.consume(db, raw, "srv-01")
    r = client.post(f"/api/peers/{peer.id}/move-org", json={"org_id": people["beta"]})
    assert r.status_code == 200, r.text
    db.expire_all()
    assert db.get(User, machine.id).org_id == people["beta"] and db.get(Peer, peer.id).org_id == people["beta"]


def test_peer_in_foreign_overlay_is_refused(client, db, people):
    ov = _overlay(db, "def-net", "10.74.0.0/24", "wg5", 51825, DEFAULT_ORG_ID)
    printer = people["printer"]
    printer.overlay_id = ov.id
    printer.assigned_ip = "10.74.0.2/32"
    db.commit()
    r = client.post(f"/api/peers/{printer.id}/move-org", json={"org_id": people["acme"]})
    assert r.status_code == 409 and "def-net" in r.json()["detail"]
    db.refresh(printer)
    assert printer.org_id == DEFAULT_ORG_ID and printer.overlay_id == ov.id  # nothing changed
    # same for the owner's devices when moving the person: all or nothing
    laptop = people["laptop"]
    laptop.overlay_id = ov.id
    laptop.assigned_ip = "10.74.0.3/32"
    db.commit()
    assert client.post(f"/api/v1/users/{people['ana'].id}/move-org", json={"org_id": people["acme"]}).status_code == 409
    db.refresh(people["ana"])
    assert people["ana"].org_id == DEFAULT_ORG_ID


def test_sites_with_lans_exit_gateway_and_hub_are_refused(client, db, people, server):
    r = client.post("/api/peers/branch-office", json={"name": "site", "device_type": "router",
                                                      "remote_subnets": ["192.168.50.0/24"]})
    assert r.status_code == 201, r.text
    assert client.post(f"/api/peers/{r.json()['id']}/move-org", json={"org_id": people["acme"]}).status_code == 409
    server.exit_peer_id = people["printer"].id
    db.commit()
    assert client.post(f"/api/peers/{people['printer'].id}/move-org", json={"org_id": people["acme"]}).status_code == 409


def test_move_guards_and_permissions(client, db, people):
    w = people
    assert client.post(f"/api/peers/{w['printer'].id}/move-org", json={"org_id": 999}).status_code == 404
    assert client.post(f"/api/peers/{w['printer'].id}/move-org", json={"org_id": DEFAULT_ORG_ID}).status_code == 409
    assert client.post("/api/peers/99999/move-org", json={"org_id": w["acme"]}).status_code == 404
    # the last superadmin of Default stays there
    r = client.post(f"/api/v1/users/{w['root'].id}/move-org", json={"org_id": w["acme"]})
    assert r.status_code == 409 and "superadministrador" in r.json()["detail"]
    other = _user(db, "root2", superadmin=True)
    r = client.post(f"/api/v1/users/{w['root'].id}/move-org", json={"org_id": w["acme"]})
    assert r.status_code == 200, r.text
    db.refresh(w["root"])
    assert w["root"].is_superadmin and w["root"].org_id == w["acme"]
    # organization admins and superadmins without the admin role cannot move anything
    _login(client, _user(db, "admin-d", DEFAULT_ORG_ID, superadmin=False))
    assert client.post(f"/api/peers/{w['printer'].id}/move-org", json={"org_id": w["acme"]}).status_code == 403
    assert client.post(f"/api/v1/users/{w['ana'].id}/move-org", json={"org_id": w["acme"]}).status_code == 403
    _login(client, _user(db, "op", superadmin=True, role="operator"))
    assert client.post(f"/api/peers/{w['printer'].id}/move-org", json={"org_id": w["acme"]}).status_code == 403
    _login(client, other)
    assert client.post(f"/api/peers/{w['printer'].id}/move-org", json={"org_id": w["acme"]}).status_code == 200


# ── Migration ─────────────────────────────────────────────────────────────────

def test_migration_a21b0c1d2e3f_up_and_down_keeps_rows(tmp_path, monkeypatch):
    from alembic import command
    from alembic.config import Config

    from app.config import settings
    from app.database import make_engine
    from tests.test_migrations import BACKEND, IS_POSTGRES, _fresh_postgres_url

    if IS_POSTGRES:
        url = _fresh_postgres_url()
        monkeypatch.setattr(settings, "database_url_override", url)
    else:
        db_file = tmp_path / "old.db"
        monkeypatch.setattr(settings, "db_path", str(db_file))
        url = f"sqlite:///{db_file}"
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    command.upgrade(cfg, "f14a0b1c2d3e")
    eng = make_engine(url)
    with eng.begin() as conn:
        conn.execute(text("INSERT INTO peer_groups (name, is_active, org_id) VALUES ('Ops', :t, 1)"), {"t": True})
        gid = conn.execute(text("SELECT id FROM peer_groups WHERE name = 'Ops'")).scalar()
        conn.execute(text("INSERT INTO ad_group_mappings (ad_group_dn, ad_group_name, netloom_group_id, enabled, "
                          "priority) VALUES ('cn=ops', 'ops', :g, :t, 0)"), {"g": gid, "t": True})
        conn.execute(text("INSERT INTO enrollment_keys (name, key_hash, key_prefix, reusable, uses, group_ids, "
                          "tunnel_mode, device_type, org_id) VALUES ('k', 'h', 'p', :f, 0, '[]', 'split', "
                          "'server', 1)"), {"f": False})
    eng.dispose()

    command.upgrade(cfg, "a21b0c1d2e3f")
    eng = make_engine(url)
    with eng.connect() as conn:
        assert conn.execute(text("SELECT org_id FROM ad_group_mappings")).all() == [(None,)]
        assert conn.execute(text("SELECT overlay_id FROM enrollment_keys")).all() == [(None,)]
        assert conn.execute(text("SELECT email_domains FROM organizations")).all() == [(None,)]
    with eng.begin() as conn:
        conn.execute(text("UPDATE organizations SET email_domains = 'corp.com'"))
        conn.execute(text("UPDATE ad_group_mappings SET org_id = 1"))
    eng.dispose()

    command.downgrade(cfg, "f14a0b1c2d3e")
    eng = make_engine(url)
    with eng.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM ad_group_mappings")).scalar() == 1
        assert conn.execute(text("SELECT COUNT(*) FROM enrollment_keys")).scalar() == 1
        assert conn.execute(text("SELECT COUNT(*) FROM organizations")).scalar() == 1
    eng.dispose()
    command.upgrade(cfg, "head")
