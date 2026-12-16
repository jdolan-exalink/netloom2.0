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
    other = User(username="otro", password_hash="x", is_admin=True, is_superadmin=False,
                 must_change_password=False, org_id=2)
    db.add(other)
    db.commit()
    _as(client, other)
    assert client.get("/api/system/smtp").status_code == 403
    assert client.put("/api/system/smtp", json={"host": "x"}).status_code == 403
