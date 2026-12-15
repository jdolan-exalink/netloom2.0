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
