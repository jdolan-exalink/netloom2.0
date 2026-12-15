"""SCIM 2.0 provisioning (docs/superpowers/specs/2026-12-15-scim-design.md)."""
import pytest

from app.models.organization import Organization
from app.models.peer import Peer
from app.models.user import User
from app.services import scim_service
from app.services.auth_service import hash_password

BASE = "/api/scim/v2"
USER_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:User"
PATCH_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:PatchOp"


@pytest.fixture
def applied(monkeypatch):
    calls = []
    from app.services import sync_service
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda db: calls.append(1))
    return calls


@pytest.fixture
def token(db, applied):
    _, raw = scim_service.create_token(db, org_id=1, name="Entra")
    return raw


def H(raw):
    return {"Authorization": f"Bearer {raw}"}


def new_user(client, raw, name="ana@corp.com", **extra):
    body = {"schemas": [USER_SCHEMA], "userName": name, "active": True,
            "emails": [{"value": name, "type": "work", "primary": True}], **extra}
    return client.post(f"{BASE}/Users", json=body, headers=H(raw))


def patch(client, raw, uid, *ops):
    return client.patch(f"{BASE}/Users/{uid}", json={"schemas": [PATCH_SCHEMA], "Operations": list(ops)},
                        headers=H(raw))


def test_without_a_valid_token_it_is_401(client, db, token):
    assert client.get(f"{BASE}/Users").status_code == 401
    assert client.get(f"{BASE}/Users", headers=H("nls_wrong")).status_code == 401
    assert client.get(f"{BASE}/Users", headers=H(token)).status_code == 200


def test_a_revoked_token_stops_at_once(client, db, token):
    t = db.query(scim_service.ScimToken).one()
    scim_service.revoke_token(db, t)
    assert client.get(f"{BASE}/Users", headers=H(token)).status_code == 401


def test_create_a_person(client, db, token):
    r = new_user(client, token, externalId="ext-1")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["userName"] == "ana@corp.com" and body["active"] is True and body["externalId"] == "ext-1"
    assert r.headers["content-type"].startswith("application/scim+json")
    u = db.query(User).filter_by(username="ana@corp.com").one()
    assert u.auth_source == "scim" and u.email == "ana@corp.com" and u.org_id == 1 and u.scim_id == body["id"]
    assert not u.is_admin and not u.is_superadmin


def test_get_and_filter_like_entra_does(client, db, token):
    uid = new_user(client, token, externalId="ext-1").json()["id"]
    new_user(client, token, "beto@corp.com")
    assert client.get(f"{BASE}/Users/{uid}", headers=H(token)).json()["userName"] == "ana@corp.com"
    r = client.get(f"{BASE}/Users", params={"filter": 'userName eq "ANA@corp.com"'}, headers=H(token)).json()
    assert r["totalResults"] == 1 and r["Resources"][0]["id"] == uid
    r = client.get(f"{BASE}/Users", params={"filter": 'externalId eq "ext-1"'}, headers=H(token)).json()
    assert [x["id"] for x in r["Resources"]] == [uid]
    r = client.get(f"{BASE}/Users", params={"startIndex": 2, "count": 1}, headers=H(token)).json()
    assert r["totalResults"] == 2 and r["startIndex"] == 2 and len(r["Resources"]) == 1
    assert client.get(f"{BASE}/Users/nope", headers=H(token)).status_code == 404


def test_an_existing_local_or_ad_account_is_never_taken(client, db, token):
    db.add_all([User(username="admin2", password_hash=hash_password("x12345678"), auth_source="local"),
                User(username="carla", password_hash="!", auth_source="ad")])
    db.commit()
    for name in ("admin2", "carla"):
        r = new_user(client, token, name)
        assert r.status_code == 409 and r.json()["scimType"] == "uniqueness"
    assert new_user(client, token).status_code == 201
    assert new_user(client, token).status_code == 409  # already provisioned


def test_deactivate_with_entra_text_booleans_and_reactivate(client, db, token):
    uid = new_user(client, token).json()["id"]
    u = db.query(User).filter_by(scim_id=uid).one()
    db.add(Peer(name="lap", public_key="k1", private_key="p", assigned_ip="100.169.0.9/32", user_id=u.id, peer_type="client",
                is_enabled=True))
    db.commit()
    r = patch(client, token, uid, {"op": "Replace", "path": "active", "value": "False"})
    assert r.status_code == 200, r.text
    db.refresh(u)
    assert not u.is_active and u.disabled_by_sync
    assert db.query(Peer).filter_by(name="lap").one().is_enabled is False
    r = patch(client, token, uid, {"op": "replace", "value": {"active": True}})
    db.refresh(u)
    assert u.is_active and not u.disabled_by_sync and db.query(Peer).filter_by(name="lap").one().is_enabled


def test_scim_does_not_reenable_a_person_disabled_by_hand(client, db, token):
    uid = new_user(client, token).json()["id"]
    u = db.query(User).filter_by(scim_id=uid).one()
    u.is_active = False  # an admin disabled it in the panel
    db.commit()
    patch(client, token, uid, {"op": "replace", "path": "active", "value": True})
    db.refresh(u)
    assert not u.is_active


def test_put_replaces_name_email_and_active(client, db, token):
    uid = new_user(client, token).json()["id"]
    r = client.put(f"{BASE}/Users/{uid}", headers=H(token), json={
        "schemas": [USER_SCHEMA], "userName": "ana.p@corp.com", "active": False,
        "emails": [{"value": "ana.p@corp.com", "primary": True}]})
    assert r.status_code == 200, r.text
    u = db.query(User).filter_by(scim_id=uid).one()
    assert u.username == "ana.p@corp.com" and u.email == "ana.p@corp.com" and not u.is_active


def test_delete_disables_unlinks_and_a_new_post_relinks(client, db, token):
    uid = new_user(client, token).json()["id"]
    assert client.delete(f"{BASE}/Users/{uid}", headers=H(token)).status_code == 204
    assert client.get(f"{BASE}/Users/{uid}", headers=H(token)).status_code == 404
    u = db.query(User).filter_by(username="ana@corp.com").one()
    assert not u.is_active and u.scim_id is None
    r = new_user(client, token)
    assert r.status_code == 201
    db.refresh(u)
    assert u.is_active and u.scim_id == r.json()["id"]


def test_a_token_only_sees_its_organization(client, db, token):
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.commit()
    _, other = scim_service.create_token(db, org_id=2, name="Okta")
    uid = new_user(client, token).json()["id"]
    assert client.get(f"{BASE}/Users/{uid}", headers=H(other)).status_code == 404
    assert client.get(f"{BASE}/Users", headers=H(other)).json()["totalResults"] == 0
    assert patch(client, other, uid, {"op": "replace", "path": "active", "value": False}).status_code == 404
    assert new_user(client, other).status_code == 409  # the username is taken in another organization


def test_superadmins_are_never_touched(client, db, token):
    uid = new_user(client, token).json()["id"]
    u = db.query(User).filter_by(scim_id=uid).one()
    u.is_superadmin = True
    db.commit()
    patch(client, token, uid, {"op": "replace", "path": "active", "value": False})
    db.refresh(u)
    assert u.is_active


# ── Task 2: groups, discovery, panel API ─────────────────────────────────────
from app.models.group import PeerGroup  # noqa: E402
from app.models.scim import ScimGroup  # noqa: E402
from app.models.user_group import UserGroup  # noqa: E402
from tests.test_overlays import _as, _user as _panel_user  # noqa: E402

GROUP_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:Group"


def groups_of(db, scim_id):
    u = db.query(User).filter_by(scim_id=scim_id).one()
    return {db.get(PeerGroup, ug.group_id).name for ug in db.query(UserGroup).filter_by(user_id=u.id)}


def new_group(client, raw, name, *members):
    return client.post(f"{BASE}/Groups", headers=H(raw), json={
        "schemas": [GROUP_SCHEMA], "displayName": name, "members": [{"value": m} for m in members]})


def gpatch(client, raw, gid, *ops):
    return client.patch(f"{BASE}/Groups/{gid}", json={"schemas": [PATCH_SCHEMA], "Operations": list(ops)},
                        headers=H(raw))


@pytest.fixture
def soporte(db):
    g = PeerGroup(name="Soporte")
    db.add(g)
    db.commit()
    return g


def test_a_group_with_a_netloom_namesake_links_itself_and_gives_its_members_the_group(client, db, token, soporte,
                                                                                         applied):
    ana = new_user(client, token).json()["id"]
    r = new_group(client, token, "soporte", ana)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["displayName"] == "soporte" and body["members"][0]["value"] == ana
    assert db.query(ScimGroup).one().peer_group_id == soporte.id
    assert groups_of(db, ana) == {"Soporte"} and applied


def test_an_unlinked_group_gives_nothing_until_an_admin_links_it(client, db, token, soporte):
    ana = new_user(client, token).json()["id"]
    gid = new_group(client, token, "VPN-Planta", ana).json()["id"]
    assert groups_of(db, ana) == set()
    admin = _panel_user(db, "root")
    _as(client, admin)
    r = client.patch(f"/api/system/scim/groups/{gid}", json={"peer_group_id": soporte.id})
    assert r.status_code == 200, r.text
    assert groups_of(db, ana) == {"Soporte"}
    client.patch(f"/api/system/scim/groups/{gid}", json={"peer_group_id": None})
    assert groups_of(db, ana) == set()


def test_patch_members_like_entra_and_okta(client, db, token, soporte):
    ana = new_user(client, token).json()["id"]
    beto = new_user(client, token, "beto@corp.com").json()["id"]
    gid = new_group(client, token, "Soporte").json()["id"]
    r = gpatch(client, token, gid, {"op": "Add", "path": "members", "value": [{"value": ana}, {"value": beto}]})
    assert r.status_code in (200, 204), r.text
    assert groups_of(db, ana) == {"Soporte"} and groups_of(db, beto) == {"Soporte"}
    gpatch(client, token, gid, {"op": "Remove", "path": f'members[value eq "{ana}"]'})
    assert groups_of(db, ana) == set() and groups_of(db, beto) == {"Soporte"}
    gpatch(client, token, gid, {"op": "replace", "path": "displayName", "value": "Soporte N2"})
    gpatch(client, token, gid, {"op": "remove", "path": "members", "value": [{"value": beto}]})
    assert groups_of(db, beto) == set()
    assert client.get(f"{BASE}/Groups/{gid}", headers=H(token)).json()["displayName"] == "Soporte N2"


def test_put_group_replaces_members_and_delete_removes_access(client, db, token, soporte):
    ana = new_user(client, token).json()["id"]
    beto = new_user(client, token, "beto@corp.com").json()["id"]
    gid = new_group(client, token, "Soporte", ana).json()["id"]
    r = client.put(f"{BASE}/Groups/{gid}", headers=H(token), json={
        "schemas": [GROUP_SCHEMA], "displayName": "Soporte", "members": [{"value": beto}]})
    assert r.status_code == 200
    assert groups_of(db, ana) == set() and groups_of(db, beto) == {"Soporte"}
    assert client.delete(f"{BASE}/Groups/{gid}", headers=H(token)).status_code == 204
    assert groups_of(db, beto) == set()
    assert client.get(f"{BASE}/Groups/{gid}", headers=H(token)).status_code == 404


def test_group_filter_and_list(client, db, token):
    gid = new_group(client, token, "Soporte").json()["id"]
    new_group(client, token, "Ventas")
    r = client.get(f"{BASE}/Groups", params={"filter": 'displayName eq "soporte"'}, headers=H(token)).json()
    assert [g["id"] for g in r["Resources"]] == [gid]
    assert client.get(f"{BASE}/Groups", headers=H(token)).json()["totalResults"] == 2


def test_groups_never_reach_local_accounts_or_other_organizations(client, db, token, soporte):
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.commit()
    _, other = scim_service.create_token(db, org_id=2, name="Okta")
    ana = new_user(client, token).json()["id"]
    # another organization's token cannot put ana in its groups, nor see this organization's groups
    r = new_group(client, other, "Soporte", ana)  # unknown members (of another organization) are ignored
    assert r.status_code == 201 and r.json()["members"] == []
    assert groups_of(db, ana) == set()
    mine = new_group(client, token, "Soporte", ana).json()["id"]
    assert client.get(f"{BASE}/Groups/{mine}", headers=H(other)).status_code == 404
    assert gpatch(client, other, mine, {"op": "add", "path": "members", "value": [{"value": ana}]}).status_code == 404
    # a local account in the group never gets its groups replaced
    local = User(username="loc", password_hash="x", auth_source="local")
    db.add(local)
    db.commit()
    local.scim_id = "fake-local"
    db.commit()
    gpatch(client, token, mine, {"op": "add", "path": "members", "value": [{"value": "fake-local"}]})
    assert db.query(UserGroup).filter_by(user_id=local.id).count() == 0


def test_discovery_endpoints(client, token):
    spc = client.get(f"{BASE}/ServiceProviderConfig", headers=H(token)).json()
    assert spc["patch"]["supported"] is True and spc["filter"]["supported"] is True and spc["bulk"]["supported"] is False
    types = client.get(f"{BASE}/ResourceTypes", headers=H(token)).json()
    assert {t["name"] for t in types["Resources"]} == {"User", "Group"}
    schemas = client.get(f"{BASE}/Schemas", headers=H(token)).json()
    assert schemas["totalResults"] == 2


def test_panel_tokens_create_once_list_and_revoke(client, db, applied):
    admin = _panel_user(db, "root")
    _as(client, admin)
    r = client.post("/api/system/scim/tokens", json={"name": "Entra", "org_id": 1})
    assert r.status_code == 201, r.text
    raw = r.json()["token"]
    assert raw.startswith("nls_")
    listed = client.get("/api/system/scim/tokens").json()
    assert listed[0]["name"] == "Entra" and "token" not in listed[0] and listed[0]["prefix"] == raw[:12]
    client.cookies.clear()
    assert client.get(f"{BASE}/Users", headers=H(raw)).status_code == 200
    _as(client, admin)
    assert client.delete(f"/api/system/scim/tokens/{listed[0]['id']}").status_code == 204
    client.cookies.clear()
    assert client.get(f"{BASE}/Users", headers=H(raw)).status_code == 401


def test_panel_lists_scim_groups_with_their_link(client, db, token, soporte):
    new_group(client, token, "Soporte")
    admin = _panel_user(db, "root")
    _as(client, admin)
    rows = client.get("/api/system/scim/groups").json()
    assert rows[0]["display_name"] == "Soporte" and rows[0]["peer_group_id"] == soporte.id and rows[0]["members"] == 0


# ── Final review fixes ───────────────────────────────────────────────────────
from tests.test_directory_sync import SOPORTE_DN, env  # noqa: E402,F401


def test_deleting_an_organization_takes_its_scim_tokens_and_groups(client, db, applied):
    """#1: with foreign keys enforced (production), leftovers made the delete fail with 500."""
    from app.models.scim import ScimGroupMember
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.commit()
    _, raw = scim_service.create_token(db, org_id=2, name="Okta")
    new_group(client, raw, "Soporte")
    admin = _panel_user(db, "root")
    _as(client, admin)
    assert client.delete("/api/organizations/2").status_code == 204
    assert db.query(scim_service.ScimToken).count() == 0 and db.query(ScimGroup).count() == 0
    assert db.query(ScimGroupMember).count() == 0


def test_an_email_of_a_domain_owned_by_another_organization_is_refused(client, db, token):
    """#2: otherwise a tenant's IdP could squat another tenant's people (SSO matches by email)."""
    db.add(Organization(id=2, name="Otra", slug="otra", email_domains="orga.com"))
    db.commit()
    r = new_user(client, token, "ceo@orga.com")
    assert r.status_code == 409 and r.json()["scimType"] == "uniqueness"
    r = client.post(f"{BASE}/Users", headers=H(token), json={
        "schemas": [USER_SCHEMA], "userName": "ceo", "emails": [{"value": "ceo@OrgA.com", "primary": True}]})
    assert r.status_code == 409
    uid = new_user(client, token).json()["id"]
    assert patch(client, token, uid, {"op": "replace", "path": "userName", "value": "x@orga.com"}).status_code == 409
    _, theirs = scim_service.create_token(db, org_id=2, name="Okta")
    assert new_user(client, theirs, "ceo@orga.com").status_code == 201  # their own domain


def test_ad_login_never_takes_a_scim_account(client, db, token, env, monkeypatch):
    """#2(d): a person with the same account name in AD must not land in the SCIM organization's row."""
    from app.services import ad_service
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.commit()
    _, other = scim_service.create_token(db, org_id=2, name="Okta")
    new_user(client, other, "jdoe")
    monkeypatch.setattr(ad_service, "authenticate_ad", lambda db, u, p: {
        "username": "jdoe", "ad_groups": [{"dn": SOPORTE_DN, "name": "VPN-Soporte"}]})
    r = client.post("/api/auth/login", json={"username": "jdoe", "password": "x", "auth_method": "ad"})
    assert r.status_code == 401
    assert db.query(User).filter_by(username="jdoe").one().auth_source == "scim"


def test_panel_offers_each_scim_group_the_groups_of_its_own_organization(client, db, applied):
    """#3: the panel asked /api/groups, scoped to the active organization."""
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.commit()
    g2 = PeerGroup(name="Planta", org_id=2)
    db.add_all([g2, PeerGroup(name="Soporte")])
    db.commit()
    _, raw = scim_service.create_token(db, org_id=2, name="Okta")
    new_group(client, raw, "Planta")
    admin = _panel_user(db, "root")
    _as(client, admin)
    row = client.get("/api/system/scim/groups").json()[0]
    assert row["peer_group_id"] == g2.id and row["options"] == [{"id": g2.id, "name": "Planta"}]
    assert row["org_name"] == "Otra"


def test_scim_group_audits_land_in_their_organization_with_the_admin(client, db, applied):
    """#4: they went to Default (leaking group names) and the panel link had no actor."""
    from app.models.audit import AuditLog
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.commit()
    g2 = PeerGroup(name="Planta", org_id=2)
    db.add(g2)
    db.commit()
    _, raw = scim_service.create_token(db, org_id=2, name="Okta")
    gid = new_group(client, raw, "Secreto").json()["id"]
    admin = _panel_user(db, "root")
    _as(client, admin)
    client.patch(f"/api/system/scim/groups/{gid}", json={"peer_group_id": g2.id})
    rows = {a.action: a for a in db.query(AuditLog).filter(AuditLog.action.like("scim.group.%"))}
    assert rows["scim.group.create"].org_id == 2
    assert rows["scim.group.link"].org_id == 2 and rows["scim.group.link"].user_id == admin.id
