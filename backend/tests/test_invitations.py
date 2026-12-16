"""Email invitations (docs/INVITACIONES.md): admin API, email, accepting with a password or SSO."""
from datetime import datetime, timedelta, timezone

import pytest

from app.models.audit import AuditLog
from app.models.group import PeerGroup
from app.models.invitation import Invitation
from app.models.organization import Organization
from app.models.server_config import ServerConfig
from app.models.user import User
from app.models.user_group import UserGroup
from app.services import invitation_service
from app.services.auth_service import create_access_token, hash_password


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


@pytest.fixture(autouse=True)
def no_wireguard(monkeypatch):
    from app.services import sync_service, wg_service
    monkeypatch.setattr(wg_service, "apply_config", lambda *a, **k: None)
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def no_real_mail(monkeypatch):
    """Never talk to a real SMTP server: any test that forgets to mock it fails loudly."""
    import smtplib

    def boom(*a, **k):
        raise AssertionError("real SMTP connection attempted")
    monkeypatch.setattr(smtplib, "SMTP", boom)
    monkeypatch.setattr(smtplib, "SMTP_SSL", boom)


@pytest.fixture
def cfg(db):
    row = ServerConfig(private_key="k", public_key="p", listen_port=51820, address="100.169.0.1/16", endpoint="vpn")
    db.add(row)
    db.commit()
    return row


@pytest.fixture
def admin(db, cfg):
    user = User(username="root", email="root@acme.test", password_hash=hash_password("secret123"),
                is_admin=True, must_change_password=False)
    db.add(user)
    db.commit()
    return user


def _as(client, user):
    client.cookies.clear()
    client.cookies.set("netloom_token", create_access_token(user.id))
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"


def _anon(client):
    client.cookies.clear()
    client.headers.pop("x-csrf-token", None)


def _invite(client, **kw):
    body = {"email": "ana@acme.test", "role": "user", **kw}
    r = client.post("/api/v1/invitations", json=body)
    assert r.status_code == 201, r.text
    return r.json()


# ── Admin API ────────────────────────────────────────────────────────────────

def test_create_stores_only_the_hash_and_returns_the_link_once(client, db, admin):
    _as(client, admin)
    out = _invite(client, email="Ana@Acme.test")
    token = out["token"]
    assert token.startswith("nli_") and len(token) > 40
    assert out["invite_url"].endswith(f"/invite/{token}")
    assert out["email"] == "ana@acme.test" and out["status"] == "pending"
    assert out["email_status"] == "not_configured"
    row = db.query(Invitation).one()
    assert row.token_hash == invitation_service.hash_token(token) and token not in row.token_hash
    assert row.created_by == admin.id and row.org_id == 1
    assert timedelta(days=6, hours=23) < row.expires_at - _utcnow() <= timedelta(days=7)
    listed = client.get("/api/v1/invitations").json()
    assert len(listed) == 1 and "token" not in listed[0] and "invite_url" not in listed[0]
    assert "token_hash" not in listed[0]
    assert listed[0]["created_by_name"] == "root"
    log = db.query(AuditLog).filter(AuditLog.action == "invitation.create").one()
    assert token not in str(log.details)


def test_expiry_days_are_bounded(client, db, admin):
    _as(client, admin)
    out = _invite(client, expires_in_days=30)
    exp = datetime.fromisoformat(out["expires_at"])
    assert timedelta(days=29) < exp - _utcnow() <= timedelta(days=30)
    for bad in (0, 31):
        r = client.post("/api/v1/invitations", json={"email": f"x{bad}@acme.test", "role": "user", "expires_in_days": bad})
        assert r.status_code == 422


def test_role_and_email_are_validated(client, db, admin):
    _as(client, admin)
    assert client.post("/api/v1/invitations", json={"email": "nope", "role": "user"}).status_code == 422
    assert client.post("/api/v1/invitations", json={"email": "a@b.test", "role": "superadmin"}).status_code == 422
    assert client.post("/api/v1/invitations", json={"email": "a@b.test", "role": "user", "language": "fr"}).status_code == 422


def test_one_pending_invitation_per_email(client, db, admin):
    _as(client, admin)
    _invite(client)
    r = client.post("/api/v1/invitations", json={"email": "ANA@acme.test", "role": "viewer"})
    assert r.status_code == 409
    # Once it is revoked or expired, a new one is fine.
    inv = db.query(Invitation).one()
    inv.expires_at = _utcnow() - timedelta(minutes=1)
    db.commit()
    _invite(client)


def test_cannot_invite_an_existing_account(client, db, admin):
    _as(client, admin)
    r = client.post("/api/v1/invitations", json={"email": "ROOT@acme.test", "role": "user"})
    assert r.status_code == 409


def test_groups_must_belong_to_the_organization(client, db, admin):
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.flush()
    db.add(PeerGroup(name="ajeno", org_id=2))
    db.add(PeerGroup(name="soporte", org_id=1))
    db.commit()
    other = db.query(PeerGroup).filter_by(name="ajeno").one()
    mine = db.query(PeerGroup).filter_by(name="soporte").one()
    _as(client, admin)
    assert client.post("/api/v1/invitations",
                       json={"email": "a@acme.test", "role": "user", "group_ids": [other.id]}).status_code == 404
    out = _invite(client, group_ids=[mine.id])
    assert out["groups"] == [{"id": mine.id, "name": "soporte"}]


def test_list_shows_every_state(client, db, admin):
    _as(client, admin)
    a = _invite(client, email="a@acme.test")
    b = _invite(client, email="b@acme.test")
    _invite(client, email="c@acme.test")
    client.post(f"/api/v1/invitations/{a['id']}/revoke")
    db.get(Invitation, b["id"]).expires_at = _utcnow() - timedelta(hours=1)
    db.commit()
    states = {i["email"]: i["status"] for i in client.get("/api/v1/invitations").json()}
    assert states == {"a@acme.test": "revoked", "b@acme.test": "expired", "c@acme.test": "pending"}
    only = client.get("/api/v1/invitations", params={"status": "pending"}).json()
    assert [i["email"] for i in only] == ["c@acme.test"]


def test_resend_replaces_token_and_expiry(client, db, admin):
    _as(client, admin)
    first = _invite(client)
    inv = db.get(Invitation, first["id"])
    inv.expires_at = _utcnow() - timedelta(days=1)
    db.commit()
    r = client.post(f"/api/v1/invitations/{first['id']}/resend", json={"expires_in_days": 3})
    assert r.status_code == 200, r.text
    again = r.json()
    assert again["token"] != first["token"] and again["status"] == "pending"
    assert timedelta(days=2) < datetime.fromisoformat(again["expires_at"]) - _utcnow() <= timedelta(days=3)
    # The old link no longer works.
    _anon(client)
    assert client.get(f"/api/auth/invitations/{first['token']}").status_code == 404
    assert client.get(f"/api/auth/invitations/{again['token']}").status_code == 200
    assert db.query(AuditLog).filter(AuditLog.action == "invitation.resend").count() == 1


def test_resend_refuses_revoked_and_accepted(client, db, admin):
    _as(client, admin)
    inv = _invite(client)
    assert client.post(f"/api/v1/invitations/{inv['id']}/revoke").status_code == 200
    assert client.post(f"/api/v1/invitations/{inv['id']}/resend", json={}).status_code == 409
    assert client.post(f"/api/v1/invitations/{inv['id']}/revoke").status_code == 409


def test_revoke_is_audited_and_kills_the_link(client, db, admin):
    _as(client, admin)
    inv = _invite(client)
    r = client.post(f"/api/v1/invitations/{inv['id']}/revoke")
    assert r.status_code == 200 and r.json()["status"] == "revoked"
    assert db.query(AuditLog).filter(AuditLog.action == "invitation.revoke").count() == 1
    _anon(client)
    r = client.get(f"/api/auth/invitations/{inv['token']}")
    assert r.status_code == 410 and r.json()["detail"] == "invitation_revoked"


def test_organizations_are_isolated(client, db, admin):
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.flush()
    db.commit()
    other_admin = User(username="otro", password_hash="x", is_admin=True, is_superadmin=False,
                       must_change_password=False, org_id=2)
    db.add(other_admin)
    db.commit()
    _as(client, admin)
    mine = _invite(client)  # superadmin, Default organization
    _as(client, other_admin)
    theirs = _invite(client, email="b@otra.test")
    assert db.get(Invitation, theirs["id"]).org_id == 2
    assert [i["email"] for i in client.get("/api/v1/invitations").json()] == ["b@otra.test"]
    assert client.post(f"/api/v1/invitations/{mine['id']}/revoke").status_code == 404
    assert client.post(f"/api/v1/invitations/{mine['id']}/resend", json={}).status_code == 404


def test_only_full_admins_manage_invitations(client, db, admin):
    op = User(username="op", password_hash="x", is_admin=True, role="operator", must_change_password=False)
    db.add(op)
    db.commit()
    _as(client, op)
    assert client.get("/api/v1/invitations").status_code == 200
    assert client.post("/api/v1/invitations", json={"email": "a@acme.test", "role": "user"}).status_code == 403


# ── Email (SMTP) ─────────────────────────────────────────────────────────────

class FakeSMTP:
    """Stands in for smtplib.SMTP / SMTP_SSL and records what would have been sent."""
    sent: list = []
    calls: list = []
    fail_with: Exception | None = None

    def __init__(self, host, port, timeout=None, context=None):
        FakeSMTP.calls.append(("connect", host, port, context is not None))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, context=None):
        FakeSMTP.calls.append(("starttls",))

    def login(self, user, password):
        FakeSMTP.calls.append(("login", user, password))

    def send_message(self, msg):
        if FakeSMTP.fail_with:
            raise FakeSMTP.fail_with
        FakeSMTP.sent.append(msg)


@pytest.fixture
def smtp(monkeypatch, db, cfg):
    import smtplib

    from app.utils import secret_box

    FakeSMTP.sent, FakeSMTP.calls, FakeSMTP.fail_with = [], [], None
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    cfg.smtp_host = "mail.acme.test"
    cfg.smtp_port = 587
    cfg.smtp_tls = "starttls"
    cfg.smtp_username = "netloom"
    cfg.smtp_password = secret_box.encrypt("pw", secret_box.SMTP)
    cfg.smtp_from = "NetLoom <vpn@acme.test>"
    db.commit()
    return FakeSMTP


def _bodies(msg):
    return {part.get_content_type(): part.get_content() for part in msg.walk() if not part.is_multipart()}


def test_invitation_is_emailed_when_smtp_is_configured(client, db, admin, smtp):
    _as(client, admin)
    out = _invite(client, language="en", role="operator")
    assert out["email_status"] == "sent" and out["email_sent_at"]
    assert ("starttls",) in smtp.calls and ("login", "netloom", "pw") in smtp.calls
    (msg,) = smtp.sent
    assert msg["To"] == "ana@acme.test" and "invited" in msg["Subject"]
    bodies = _bodies(msg)
    assert out["invite_url"] in bodies["text/plain"] and "operator" in bodies["text/plain"]
    assert out["invite_url"] in bodies["text/html"]


def test_spanish_is_the_default_language(client, db, admin, smtp):
    _as(client, admin)
    _invite(client)
    assert "Te invitaron" in smtp.sent[0]["Subject"]
    assert "usuario de VPN" in _bodies(smtp.sent[0])["text/plain"]


def test_smtp_errors_never_block_the_invitation(client, db, admin, smtp):
    import smtplib

    smtp.fail_with = smtplib.SMTPRecipientsRefused({"ana@acme.test": (550, b"no")})
    _as(client, admin)
    out = _invite(client)
    assert out["email_status"] == "failed" and "SMTP" in out["email_error"]
    assert out["token"] and db.query(Invitation).one().email_error
    # Resending clears the error when it works.
    smtp.fail_with = None
    again = client.post(f"/api/v1/invitations/{out['id']}/resend", json={}).json()
    assert again["email_status"] == "sent" and again["email_error"] is None


def test_unreachable_smtp_server_is_reported(client, db, admin, smtp, monkeypatch):
    import smtplib

    def refuse(*a, **k):
        raise ConnectionRefusedError("refused")
    monkeypatch.setattr(smtplib, "SMTP", refuse)
    _as(client, admin)
    out = _invite(client)
    assert out["email_status"] == "failed" and "mail.acme.test:587" in out["email_error"]


def test_smtp_settings_keep_the_password_secret(client, db, admin):
    _as(client, admin)
    r = client.put("/api/system/smtp", json={"host": "smtp.acme.test", "port": 465, "tls": "tls",
                                             "username": "u", "password": "s3cret", "from_address": "vpn@acme.test"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["configured"] and body["has_password"] and "s3cret" not in r.text
    row = db.query(ServerConfig).one()
    assert row.smtp_password and "s3cret" not in row.smtp_password
    log = db.query(AuditLog).filter(AuditLog.action == "smtp.settings").one()
    assert "s3cret" not in str(log.details)
    # Omitted password keeps it; "" clears it.
    assert client.put("/api/system/smtp", json={"port": 2525}).json()["has_password"] is True
    assert client.put("/api/system/smtp", json={"password": ""}).json()["has_password"] is False
    assert client.put("/api/system/smtp", json={"from_address": "nope"}).status_code == 422
    assert client.put("/api/system/smtp", json={"tls": "ssl3"}).status_code == 422


def test_smtp_test_email(client, db, admin, smtp):
    _as(client, admin)
    r = client.post("/api/system/smtp/test", json={"to": "me@acme.test"})
    assert r.status_code == 200, r.text
    assert smtp.sent[0]["To"] == "me@acme.test"
    smtp.fail_with = smtplib_error()
    r = client.post("/api/system/smtp/test", json={"to": "me@acme.test"})
    assert r.status_code == 502 and "SMTP" in r.json()["detail"]


def smtplib_error():
    import smtplib
    return smtplib.SMTPDataError(554, b"rejected")


def test_direct_tls_mode(client, db, admin, smtp):
    cfg = db.query(ServerConfig).one()
    cfg.smtp_tls, cfg.smtp_port, cfg.smtp_username = "tls", 465, None
    db.commit()
    _as(client, admin)
    client.post("/api/system/smtp/test", json={"to": "me@acme.test"})
    assert ("starttls",) not in smtp.calls and smtp.calls[0] == ("connect", "mail.acme.test", 465, True)
    assert not any(c[0] == "login" for c in smtp.calls)


def test_smtp_settings_are_for_superadmins_only(client, db, admin):
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.flush()
    other = User(username="otro", password_hash="x", is_admin=True, is_superadmin=False,
                 must_change_password=False, org_id=2)
    db.add(other)
    db.commit()
    _as(client, other)
    assert client.get("/api/system/smtp").status_code == 403
    assert client.put("/api/system/smtp", json={"host": "x"}).status_code == 403


# ── Accepting ────────────────────────────────────────────────────────────────

def _accept(client, token, **kw):
    body = {"username": "ana", "password": "nueva-clave-1", "password_confirm": "nueva-clave-1", **kw}
    return client.post(f"/api/auth/invitations/{token}/accept", json=body)


def test_public_summary_shows_only_org_email_and_role(client, db, admin):
    _as(client, admin)
    inv = _invite(client, role="viewer")
    _anon(client)
    r = client.get(f"/api/auth/invitations/{inv['token']}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"org_name", "email", "role", "expires_at", "suggested_username", "sso_enabled", "sso_label"}
    assert body["org_name"] == "Default" and body["email"] == "ana@acme.test" and body["role"] == "viewer"
    assert body["suggested_username"] == "ana" and body["sso_enabled"] is False
    assert r.headers["cache-control"] == "no-store"
    assert client.get("/api/auth/invitations/nli_unknown").json()["detail"] == "invitation_not_found"
    assert client.get("/api/auth/invitations/whatever").status_code == 404


def test_suggested_username_avoids_taken_names(client, db, admin):
    db.add(User(username="ana", password_hash="x"))
    db.commit()
    _as(client, admin)
    inv = _invite(client, email="Ana@acme.test")
    _anon(client)
    assert client.get(f"/api/auth/invitations/{inv['token']}").json()["suggested_username"] == "ana-2"


def test_vpn_user_accepts_with_a_password(client, db, admin):
    g = PeerGroup(name="soporte", org_id=1)
    db.add(g)
    db.commit()
    _as(client, admin)
    inv = _invite(client, group_ids=[g.id])
    _anon(client)
    r = _accept(client, inv["token"], username="Ana_R")
    assert r.status_code == 200, r.text
    assert r.json() == {"username": "ana_r", "dashboard": False}
    assert "netloom_token" not in r.cookies  # VPN people never get a dashboard session
    user = db.query(User).filter_by(username="ana_r").one()
    assert user.email == "ana@acme.test" and not user.is_admin and user.role == "viewer"
    assert user.auth_source == "local" and not user.must_change_password and user.org_id == 1
    names = {name for (name,) in db.query(PeerGroup.name).join(UserGroup, UserGroup.group_id == PeerGroup.id)
             .filter(UserGroup.user_id == user.id)}
    assert names == {"All", "soporte"}
    row = db.get(Invitation, inv["id"])
    assert row.accepted_at and row.accepted_user_id == user.id
    log = db.query(AuditLog).filter(AuditLog.action == "invitation.accept").one()
    assert log.details and "password" in str(log.details) and "nueva-clave-1" not in str(log.details)
    # The VPN account signs in to the client API with that password.
    from app.services.auth_service import authenticate_user
    assert authenticate_user(db, "ana_r", "nueva-clave-1") is not None
    # A used link is dead.
    again = _accept(client, inv["token"], username="otra")
    assert again.status_code == 410 and again.json()["detail"] == "invitation_accepted"


def test_dashboard_role_accepts_and_is_signed_in(client, db, admin):
    _as(client, admin)
    inv = _invite(client, role="operator")
    _anon(client)
    r = _accept(client, inv["token"])
    assert r.status_code == 200 and r.json()["dashboard"] is True
    assert "netloom_token" in r.cookies and "csrf_token" in r.cookies
    me = client.get("/api/auth/me").json()
    assert me["username"] == "ana" and me["role"] == "operator" and me["is_superadmin"] is False


def test_forced_mfa_still_applies_to_invited_admins(client, db, admin, cfg):
    _as(client, admin)
    inv = _invite(client, role="admin")
    cfg.mfa_required = True
    db.commit()
    _anon(client)
    assert _accept(client, inv["token"]).status_code == 200
    assert client.get("/api/auth/me").json()["mfa_setup_required"] is True
    assert client.get("/api/peers").json()["detail"] == "mfa_setup_required"


def test_accept_validates_password_and_username(client, db, admin):
    _as(client, admin)
    inv = _invite(client)
    _anon(client)
    assert _accept(client, inv["token"], password="corta", password_confirm="corta").status_code == 422
    r = _accept(client, inv["token"], password_confirm="otra-clave-1")
    assert r.status_code == 400 and r.json()["detail"] == "password_mismatch"
    assert _accept(client, inv["token"], username="a b").status_code == 422
    r = _accept(client, inv["token"], username="root")
    assert r.status_code == 409 and r.json()["detail"] == "username_taken"
    assert db.get(Invitation, inv["id"]).accepted_at is None  # still usable
    assert _accept(client, inv["token"]).status_code == 200


def test_expired_and_revoked_links_never_create_accounts(client, db, admin):
    _as(client, admin)
    a = _invite(client, email="a@acme.test")
    b = _invite(client, email="b@acme.test")
    client.post(f"/api/v1/invitations/{b['id']}/revoke")
    db.get(Invitation, a["id"]).expires_at = _utcnow() - timedelta(seconds=1)
    db.commit()
    _anon(client)
    r = _accept(client, a["token"], username="aaa")
    assert r.status_code == 410 and r.json()["detail"] == "invitation_expired"
    r = _accept(client, b["token"], username="bbb")
    assert r.status_code == 410 and r.json()["detail"] == "invitation_revoked"
    assert db.query(User).filter(User.username.in_(["aaa", "bbb"])).count() == 0


def test_email_taken_meanwhile_is_refused(client, db, admin):
    _as(client, admin)
    inv = _invite(client)
    db.add(User(username="ana-otra", email="ANA@acme.test", password_hash="x"))
    db.commit()
    _anon(client)
    r = _accept(client, inv["token"])
    assert r.status_code == 409 and r.json()["detail"] == "email_taken"


def test_invited_into_another_organization(client, db, admin):
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.flush()
    db.add(PeerGroup(name="ventas", org_id=2))
    db.commit()
    g = db.query(PeerGroup).filter_by(name="ventas").one()
    org_admin = User(username="jefa", password_hash="x", is_admin=True, is_superadmin=False,
                     must_change_password=False, org_id=2)
    db.add(org_admin)
    db.commit()
    _as(client, org_admin)
    inv = _invite(client, role="admin", group_ids=[g.id])
    _anon(client)
    assert client.get(f"/api/auth/invitations/{inv['token']}").json()["org_name"] == "Otra"
    assert _accept(client, inv["token"]).status_code == 200
    user = db.query(User).filter_by(username="ana").one()
    assert user.org_id == 2 and user.is_admin and not user.is_superadmin
    groups = {gid for (gid,) in db.query(UserGroup.group_id).filter(UserGroup.user_id == user.id)}
    assert g.id in groups and all(db.get(PeerGroup, x).org_id == 2 for x in groups)


def test_public_endpoints_are_rate_limited(client, db, admin):
    _anon(client)
    codes = [client.get("/api/auth/invitations/nli_nope").status_code for _ in range(12)]
    assert codes[:10] == [404] * 10 and codes[-1] == 429


# ── Accepting with SSO ───────────────────────────────────────────────────────

@pytest.fixture
def idp(monkeypatch, db, cfg):
    import time
    import urllib.parse

    from jose import jwt

    from app.services import oidc_service
    from app.utils import secret_box
    from tests.test_roles_mfa_oidc import ISSUER, JWK, META, PEM, _Resp

    oidc_service._cache.clear()
    claims = {"sub": "abc", "email": "ana@acme.test", "email_verified": True}
    state = {"nonce": None}

    def fake_get(url, timeout=10):
        return _Resp(META if url.endswith("openid-configuration") else {"keys": [JWK]})

    def fake_post(url, data, timeout=10):
        token = jwt.encode({**claims, "iss": ISSUER, "aud": "netloom", "exp": int(time.time()) + 300,
                            "iat": int(time.time()), "nonce": state["nonce"]}, PEM, algorithm="RS256",
                           headers={"kid": "k1"})
        return _Resp({"id_token": token})

    monkeypatch.setattr(oidc_service.httpx, "get", fake_get)
    monkeypatch.setattr(oidc_service.httpx, "post", fake_post)
    cfg.oidc_enabled, cfg.oidc_issuer, cfg.oidc_client_id = True, ISSUER, "netloom"
    cfg.oidc_client_secret = secret_box.encrypt("s3cret", secret_box.OIDC)
    cfg.oidc_button_label = "Google"
    db.commit()

    def round_trip(client, token):
        start = client.get(f"/api/auth/oidc/start?invite={token}", follow_redirects=False)
        assert start.status_code == 303
        loc = start.headers["location"]
        if not loc.startswith(ISSUER):
            return start
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(loc).query))
        state["nonce"] = q["nonce"]
        return client.get(f"/api/auth/oidc/callback?code=c&state={q['state']}", follow_redirects=False)

    return claims, round_trip


def test_sso_accept_binds_the_identity(client, db, admin, idp):
    claims, round_trip = idp
    _as(client, admin)
    inv = _invite(client, role="viewer")
    _anon(client)
    summary = client.get(f"/api/auth/invitations/{inv['token']}").json()
    assert summary["sso_enabled"] is True and summary["sso_label"] == "Google"
    r = round_trip(client, inv["token"])
    assert r.status_code == 303 and r.headers["location"] == "/", r.headers["location"]
    assert "netloom_token" in r.cookies
    user = db.query(User).filter_by(email="ana@acme.test").one()
    assert user.oidc_subject.endswith("|abc") and user.auth_source == "oidc" and user.role == "viewer"
    assert user.password_hash.startswith("!")
    assert db.get(Invitation, inv["id"]).accepted_user_id == user.id
    assert "oidc" in str(db.query(AuditLog).filter(AuditLog.action == "invitation.accept").one().details)


def test_sso_accept_for_a_vpn_user_goes_to_the_done_page(client, db, admin, idp):
    _claims, round_trip = idp
    _as(client, admin)
    inv = _invite(client)
    _anon(client)
    r = round_trip(client, inv["token"])
    assert r.headers["location"] == "/invite/done?sso=1" and "netloom_token" not in r.cookies
    assert not db.query(User).filter_by(email="ana@acme.test").one().is_admin


def test_sso_email_must_match_the_invitation(client, db, admin, idp):
    claims, round_trip = idp
    claims["email"] = "otra@acme.test"
    _as(client, admin)
    inv = _invite(client)
    _anon(client)
    r = round_trip(client, inv["token"])
    assert r.headers["location"].startswith(f"/invite/{inv['token']}?sso_error=sso_email_mismatch")
    assert db.query(User).filter_by(email="ana@acme.test").count() == 0
    assert db.get(Invitation, inv["id"]).accepted_at is None


def test_sso_unverified_email_is_refused(client, db, admin, idp):
    claims, round_trip = idp
    claims["email_verified"] = False
    _as(client, admin)
    inv = _invite(client)
    _anon(client)
    assert "sso_email_unverified" in round_trip(client, inv["token"]).headers["location"]


def test_sso_identity_already_linked_is_refused(client, db, admin, idp):
    _claims, round_trip = idp
    from tests.test_roles_mfa_oidc import ISSUER
    db.add(User(username="vieja", password_hash="x", oidc_subject=f"{ISSUER}|abc"))
    db.commit()
    _as(client, admin)
    inv = _invite(client)
    _anon(client)
    assert "sso_identity_linked" in round_trip(client, inv["token"]).headers["location"]


def test_sso_start_with_a_dead_invitation_goes_back_to_the_page(client, db, admin, idp):
    _claims, round_trip = idp
    _as(client, admin)
    inv = _invite(client)
    client.post(f"/api/v1/invitations/{inv['id']}/revoke")
    _anon(client)
    r = round_trip(client, inv["token"])
    assert r.headers["location"] == f"/invite/{inv['token']}?sso_error=invitation_revoked"


def test_plain_sso_sign_in_is_unchanged(client, db, admin, idp):
    """Without an invitation the callback still only signs in existing administrators."""
    import urllib.parse
    _claims, _rt = idp
    _anon(client)
    start = client.get("/api/auth/oidc/start", follow_redirects=False)
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(start.headers["location"]).query))
    assert q["client_id"] == "netloom"


# ── Review fixes ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("line", [
    '1.2.3.4:5 - "GET /api/auth/invitations/nli_SeCrEt-tok_EN HTTP/1.1" 200',
    '1.2.3.4:5 - "POST /api/auth/invitations/nli_SeCrEt-tok_EN/accept HTTP/1.1" 200',
    '1.2.3.4:5 - "GET /api/auth/oidc/start?invite=nli_SeCrEt-tok_EN HTTP/1.1" 303',
    '1.2.3.4:5 - "GET /invite/nli_SeCrEt-tok_EN HTTP/1.1" 200',
])
def test_invite_tokens_are_redacted_from_logs(line):
    import logging

    from app.utils.log_redact import RedactTokens

    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, "%s", (line,), None)
    RedactTokens().filter(record)
    msg = record.getMessage()
    assert "SeCrEt" not in msg and "[redacted]" in msg


def test_invite_redaction_of_a_bare_invite_parameter():
    from app.utils.log_redact import redact
    assert "abc" not in redact("GET /api/auth/oidc/start?invite=abc&x=1") and "x=1" in redact("?invite=abc&x=1")


def test_opening_invitation_links_does_not_lock_out_panel_login(client, db, admin):
    _as(client, admin)
    inv = _invite(client)
    _anon(client)
    # A whole office behind one NAT opens the same (valid) link many times.
    for _ in range(30):
        assert client.get(f"/api/auth/invitations/{inv['token']}").status_code == 200
    r = client.post("/api/auth/login", json={"username": "root", "password": "secret123"})
    assert r.status_code == 200, r.text


def test_failed_invitation_lookups_and_accepts_are_limited_apart_from_login(client, db, admin):
    _anon(client)
    for _ in range(10):
        assert client.get("/api/auth/invitations/nli_nope").status_code == 404
    assert client.get("/api/auth/invitations/nli_nope").status_code == 429
    # Panel login has its own bucket.
    assert client.post("/api/auth/login", json={"username": "root", "password": "secret123"}).status_code == 200


def test_accept_attempts_are_limited(client, db, admin):
    _anon(client)
    codes = [_accept(client, "nli_nope").status_code for _ in range(11)]
    assert codes[:10] == [404] * 10 and codes[10] == 429


def test_changing_smtp_host_user_or_tls_needs_the_password_again(client, db, admin):
    _as(client, admin)
    client.put("/api/system/smtp", json={"host": "smtp.acme.test", "username": "u", "password": "pw",
                                         "from_address": "vpn@acme.test", "tls": "starttls"})
    for change in ({"host": "evil.test"}, {"username": "otro"}, {"tls": "none"}):
        r = client.put("/api/system/smtp", json=change)
        assert r.status_code == 422, change
    assert db.query(ServerConfig).one().smtp_host == "smtp.acme.test"
    # Same values, or a new password, are fine.
    assert client.put("/api/system/smtp", json={"host": "smtp.acme.test", "port": 2525}).status_code == 200
    r = client.put("/api/system/smtp", json={"host": "mail.acme.test", "password": "pw2"})
    assert r.status_code == 200 and r.json()["has_password"]
    r = client.put("/api/system/smtp", json={"tls": "tls", "password": ""})
    assert r.status_code == 200 and not r.json()["has_password"]



def test_sso_refusals_are_audited_in_the_invitations_org(client, db, admin, idp):
    claims, round_trip = idp
    claims["email"] = "otra@acme.test"
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.flush()
    jefa = User(username="jefa", password_hash="x", is_admin=True, is_superadmin=False,
                must_change_password=False, org_id=2)
    db.add(jefa)
    db.commit()
    _as(client, jefa)
    inv = _invite(client)
    _anon(client)
    round_trip(client, inv["token"])
    log = db.query(AuditLog).filter(AuditLog.action == "invitation.sso_refused").one()
    assert log.org_id == 2 and log.ip_address


@pytest.mark.parametrize("verified,ok", [(True, True), ("true", True), (None, False), (False, False), ("false", False)])
def test_sso_requires_a_verified_email(client, db, admin, idp, verified, ok):
    claims, round_trip = idp
    if verified is None:
        claims.pop("email_verified")
    else:
        claims["email_verified"] = verified
    _as(client, admin)
    inv = _invite(client)
    _anon(client)
    loc = round_trip(client, inv["token"]).headers["location"]
    if ok:
        assert loc == "/invite/done?sso=1"
    else:
        assert "sso_email_unverified" in loc


def test_smtp_errors_are_detailed_only_for_superadmins(client, db, admin, smtp):
    import smtplib

    smtp.fail_with = smtplib.SMTPDataError(554, b"mail.acme.test says no")
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.flush()
    jefa = User(username="jefa", password_hash="x", is_admin=True, is_superadmin=False,
                must_change_password=False, org_id=2)
    db.add(jefa)
    db.commit()
    _as(client, jefa)
    out = _invite(client)
    assert out["email_status"] == "failed" and out["email_error"] == "email_failed"
    assert client.get("/api/v1/invitations").json()[0]["email_error"] == "email_failed"
    _as(client, admin)
    detail = client.get("/api/v1/invitations").json()[0]["email_error"]
    assert "says no" in detail


def test_race_on_the_email_reports_email_taken(client, db, admin, monkeypatch):
    _as(client, admin)
    inv = db.get(Invitation, _invite(client)["id"])
    real = invitation_service._email_has_account
    calls = {"n": 0}

    def first_free(db_, email):
        calls["n"] += 1
        if calls["n"] == 1:  # someone takes the email right after this check
            db_.add(User(username="ladrona", email=email, password_hash="x"))
            db_.commit()
            return False
        return real(db_, email)
    monkeypatch.setattr(invitation_service, "_email_has_account", first_free)
    with pytest.raises(invitation_service.InvitationError) as e:
        invitation_service._create_account(db, inv, username="ana", password_hash="x", auth_source="local")
    assert e.value.detail == "email_taken"


def test_public_panel_url_is_used_for_links(client, db, admin):
    _as(client, admin)
    r = client.put("/api/system/smtp", json={"public_url": "https://vpn.acme.test/"})
    assert r.status_code == 200 and r.json()["public_url"] == "https://vpn.acme.test"
    out = _invite(client)
    assert out["invite_url"] == f"https://vpn.acme.test/invite/{out['token']}"
    for bad in ("ftp://x", "https://x/path?q=1", "vpn.acme.test"):
        assert client.put("/api/system/smtp", json={"public_url": bad}).status_code == 422, bad
    assert client.put("/api/system/smtp", json={"public_url": ""}).json()["public_url"] is None


def test_org_admin_cannot_pick_the_organization(client, db, admin):
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.flush()
    jefa = User(username="jefa", password_hash="x", is_admin=True, is_superadmin=False,
                must_change_password=False, org_id=2)
    db.add(jefa)
    db.commit()
    _as(client, jefa)
    r = client.post("/api/v1/invitations", json={"email": "a@acme.test", "role": "user", "org_id": 1})
    assert r.status_code == 403
