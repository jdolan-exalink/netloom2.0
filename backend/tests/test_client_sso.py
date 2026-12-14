"""SSO for the desktop app: the hub brokers the OIDC login, the app collects the session."""
import base64
import os
import time
import urllib.parse

import pytest
from jose import jwt

from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services import oidc_service
from app.services.auth_service import hash_password
from tests.test_roles_mfa_oidc import ISSUER, JWK, META, PEM, _Resp, _as, _user


def _pub() -> str:
    return base64.b64encode(os.urandom(32)).decode()


@pytest.fixture
def server(db, monkeypatch):
    from app.services import sync_service, wg_service
    monkeypatch.setattr(wg_service, "apply_config", lambda *a, **k: None)
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: {})
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda *a, **k: None)
    cfg = ServerConfig(private_key="k", public_key="p", listen_port=51820, address="100.169.0.1/16", endpoint="vpn")
    db.add(cfg)
    db.commit()
    return cfg


@pytest.fixture
def idp(monkeypatch, db, server):
    oidc_service._cache.clear()
    claims = {"sub": "abc", "email": "ana@corp.com", "email_verified": True}
    seen = {"nonce": None}

    def fake_get(url, timeout=10):
        return _Resp(META if url.endswith("openid-configuration") else {"keys": [JWK]})

    def fake_post(url, data, timeout=10):
        assert data["code_verifier"] and data["redirect_uri"].endswith("/api/auth/oidc/callback")
        token = jwt.encode({**claims, "iss": ISSUER, "aud": "netloom", "exp": int(time.time()) + 300,
                            "iat": int(time.time()), "nonce": seen["nonce"]}, PEM, algorithm="RS256",
                           headers={"kid": "k1"})
        return _Resp({"id_token": token})

    monkeypatch.setattr(oidc_service.httpx, "get", fake_get)
    monkeypatch.setattr(oidc_service.httpx, "post", fake_post)
    return seen, claims


def _configure(client, db, **extra):
    root = _user(db, "root", email="root@corp.com")
    _as(client, root)
    r = client.put("/api/system/sso", json={"oidc_enabled": True, "oidc_issuer": ISSUER, "oidc_client_id": "netloom",
                                            "oidc_client_secret": "s3cret", "oidc_button_label": "Google", **extra})
    assert r.status_code == 200, r.text
    client.cookies.clear()
    client.headers.pop("x-csrf-token", None)
    return root


# --- Task 1 ----------------------------------------------------------------------------------

def test_put_sso_saves_the_redirect_uri(client, db, idp):
    _configure(client, db)
    cfg = db.query(ServerConfig).one()
    db.refresh(cfg)
    assert cfg.oidc_redirect_uri and cfg.oidc_redirect_uri.endswith("/api/auth/oidc/callback")


def test_client_settings_advertise_sso(client, db, idp):
    assert client.get("/api/v1/client/settings").json()["sso"] == {"enabled": False, "label": None}
    _configure(client, db)
    assert client.get("/api/v1/client/settings").json()["sso"] == {"enabled": True, "label": "Google"}
    cfg = db.query(ServerConfig).one()
    cfg.oidc_redirect_uri = None  # configured before this version: not offered until saved again
    db.commit()
    assert client.get("/api/v1/client/settings").json()["sso"]["enabled"] is False


def test_autoprovision_setting_round_trip(client, db, idp):
    root = _configure(client, db)
    _as(client, root)
    assert client.get("/api/system/sso").json()["oidc_client_autoprovision"] is True
    r = client.put("/api/system/sso", json={"oidc_client_autoprovision": False})
    assert r.status_code == 200 and r.json()["oidc_client_autoprovision"] is False


# --- Task 3: the brokered flow ----------------------------------------------------------------

def _start(client, **body):
    r = client.post("/api/v1/client/sso/start", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _browser(client, seen, started, confirm=True):
    """What the person's browser does: the panel link, the provider, back to the callback."""
    url = urllib.parse.urlsplit(started["browser_url"])
    go = client.get(url.path, follow_redirects=False)
    assert go.status_code == 303, go.text
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(go.headers["location"]).query))
    assert q["redirect_uri"].endswith("/api/auth/oidc/callback") and q["state"] == f"c.{started['login_id']}"
    seen["nonce"] = q["nonce"]
    back = client.get(f"/api/auth/oidc/callback?code=c&state={q['state']}", follow_redirects=False)
    if not confirm or 'name="code"' not in back.text:
        return back
    return _confirm(client, started)


def _confirm(client, started, code=None):
    """The person types the code their app shows, in the browser that signed in."""
    return client.post(f"/api/auth/oidc/client/{started['login_id']}/confirm",
                       data={"code": code or started["user_code"]}, follow_redirects=False)


def _poll(client, started, secret=None):
    return client.post("/api/v1/client/sso/poll",
                       json={"login_id": started["login_id"], "secret": secret or started["secret"]})


def _vpn_user(db, name="ana", email="ana@corp.com", **kw):
    u = User(username=name, email=email, password_hash=hash_password("secreta123"), must_change_password=False, **kw)
    db.add(u)
    db.commit()
    return u


def _own_domain(client, db, root, domain="corp.com"):
    from app.models.organization import DEFAULT_ORG_ID, Organization
    org = db.get(Organization, DEFAULT_ORG_ID)
    org.email_domains = domain
    db.commit()


def test_sso_login_end_to_end(client, db, idp):
    seen, _ = idp
    _configure(client, db)
    ana = _vpn_user(db)
    started = _start(client, public_key=_pub(), os="windows")
    assert started["browser_url"].startswith("http://testserver/api/auth/oidc/client/")
    assert started["secret"] not in started["browser_url"]
    assert _poll(client, started).status_code == 202
    done = _browser(client, seen, started)
    assert done.status_code == 200 and "volvé a la app" in done.text
    r = _poll(client, started)
    assert r.status_code == 200, r.text
    db.refresh(ana)
    assert ana.oidc_subject == f"{ISSUER}|abc"
    cfg = client.get("/api/v1/client/config", headers={"Authorization": f"Bearer {r.json()['access_token']}"})
    assert cfg.status_code == 200 and cfg.json()["metadata"]["peer_id"] == r.json()["device_id"]


def test_sso_provisions_vpn_user_for_owned_domain(client, db, idp):
    seen, claims = idp
    root = _configure(client, db)
    _own_domain(client, db, root)
    claims["email"] = "nuevo@corp.com"
    started = _start(client, public_key=_pub())
    _browser(client, seen, started)
    r = _poll(client, started)
    assert r.status_code == 200, r.text
    user = db.query(User).filter(User.email == "nuevo@corp.com").one()
    assert (user.is_admin, user.auth_source, user.oidc_subject) == (False, "oidc", f"{ISSUER}|abc")
    from app.models.user_group import UserGroup
    assert db.query(UserGroup).filter(UserGroup.user_id == user.id).count() == 1  # the organization's default
    # Still no dashboard access.
    from tests.test_roles_mfa_oidc import _round_trip
    assert "sso_error" in _round_trip(client, seen).headers["location"]


def test_sso_refuses_unknown_domain(client, db, idp):
    seen, claims = idp
    _configure(client, db)
    claims["email"] = "nadie@otra.com"
    started = _start(client)
    done = _browser(client, seen, started)
    assert "no tiene acceso a la VPN" in done.text
    r = _poll(client, started)
    assert r.status_code == 401 and "no tiene acceso a la VPN" in r.json()["detail"]


def test_autoprovision_off_refuses(client, db, idp):
    seen, claims = idp
    root = _configure(client, db, oidc_client_autoprovision=False)
    _own_domain(client, db, root)
    claims["email"] = "nuevo@corp.com"
    started = _start(client)
    _browser(client, seen, started)
    assert _poll(client, started).status_code == 401
    assert db.query(User).filter(User.email == "nuevo@corp.com").count() == 0


def test_inactive_user_refused(client, db, idp):
    seen, _ = idp
    _configure(client, db)
    _vpn_user(db, is_active=False)
    started = _start(client)
    _browser(client, seen, started)
    assert _poll(client, started).status_code == 401


def test_poll_needs_the_secret(client, db, idp):
    seen, _ = idp
    _configure(client, db)
    _vpn_user(db)
    started = _start(client)
    _browser(client, seen, started)
    assert _poll(client, started, secret="adivinado").status_code == 404
    r = client.post("/api/v1/client/sso/poll", json={"login_id": "nope", "secret": started["secret"]})
    assert r.status_code == 404
    assert _poll(client, started).status_code == 200  # the real app still gets it


def test_login_is_collected_once(client, db, idp):
    seen, _ = idp
    _configure(client, db)
    _vpn_user(db)
    started = _start(client)
    _browser(client, seen, started)
    assert _poll(client, started).status_code == 200
    assert _poll(client, started).status_code == 410


def test_expired_login(client, db, idp):
    from datetime import datetime, timedelta, timezone
    from app.models.client_sso_login import ClientSsoLogin
    seen, _ = idp
    _configure(client, db)
    _vpn_user(db)
    started = _start(client)
    row = db.get(ClientSsoLogin, started["login_id"])
    row.expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=1)
    db.commit()
    url = urllib.parse.urlsplit(started["browser_url"])
    assert client.get(url.path, follow_redirects=False).status_code == 410
    assert _poll(client, started).status_code == 410


def test_callback_replay_refused(client, db, idp):
    seen, _ = idp
    _configure(client, db)
    ana = _vpn_user(db)
    started = _start(client)
    _browser(client, seen, started)
    assert _poll(client, started).status_code == 200
    again = client.get(f"/api/auth/oidc/callback?code=c&state=c.{started['login_id']}", follow_redirects=False)
    assert again.status_code == 400
    assert _poll(client, started).status_code == 410


def test_start_requires_key_with_approval(client, db, idp):
    _configure(client, db)
    cfg = db.query(ServerConfig).one()
    cfg.device_approval_required = True
    db.commit()
    r = client.post("/api/v1/client/sso/start", json={})
    assert r.status_code == 400 and "public_key" in r.json()["detail"]
    assert client.post("/api/v1/client/sso/start", json={"public_key": "nope"}).status_code == 400


def test_sso_with_approval_leaves_device_pending(client, db, idp):
    seen, _ = idp
    _configure(client, db)
    ana = _vpn_user(db)
    cfg = db.query(ServerConfig).one()
    cfg.device_approval_required = True
    db.commit()
    started = _start(client, public_key=_pub())
    _browser(client, seen, started)
    r = _poll(client, started)
    assert r.status_code == 200 and r.json()["approval_status"] == "pending"
    peer = db.query(Peer).filter(Peer.user_id == ana.id).one()
    assert peer.approval_status == "pending"


def test_sso_unavailable_without_configuration(client, db, server):
    assert client.post("/api/v1/client/sso/start", json={}).status_code == 404


def test_provider_refusal_fails_the_login(client, db, idp):
    _configure(client, db)
    started = _start(client)
    r = client.get(f"/api/auth/oidc/callback?error=access_denied&state=c.{started['login_id']}", follow_redirects=False)
    assert "access_denied" in r.text
    poll = _poll(client, started)
    assert poll.status_code == 401 and "access_denied" in poll.json()["detail"]


# --- Final review fixes -----------------------------------------------------------------------

def test_signing_in_alone_does_not_hand_over_the_session(client, db, idp):
    """A link someone else started: signing in at the provider is not enough, the person has to
    type the code shown by the app that started it."""
    seen, _ = idp
    _configure(client, db)
    _vpn_user(db)
    started = _start(client, public_key=_pub(), os="windows")
    assert len(started["user_code"]) == 7 and started["user_code"][3] == "-"
    page = _browser(client, seen, started, confirm=False)
    assert page.status_code == 200 and 'name="code"' in page.text
    assert started["user_code"] not in page.text  # the page never shows the code
    assert "windows" in page.text and "testclient" in page.text  # what started it, and from where
    assert _poll(client, started).status_code == 202


def test_confirm_needs_the_right_code(client, db, idp):
    seen, _ = idp
    _configure(client, db)
    _vpn_user(db)
    started = _start(client)
    _browser(client, seen, started, confirm=False)
    assert _confirm(client, started, "AAA-AAA").status_code == 400
    assert _poll(client, started).status_code == 202
    assert _confirm(client, started, started["user_code"].lower().replace("-", "")).status_code == 200
    assert _poll(client, started).status_code == 200


def test_too_many_wrong_codes_fail_the_login(client, db, idp):
    seen, _ = idp
    _configure(client, db)
    _vpn_user(db)
    started = _start(client)
    _browser(client, seen, started, confirm=False)
    for _ in range(5):
        _confirm(client, started, "AAA-AAA")
    assert _confirm(client, started).status_code == 400
    assert _poll(client, started).status_code == 401


def test_confirm_needs_the_browser_that_signed_in(client, db, idp):
    seen, _ = idp
    _configure(client, db)
    _vpn_user(db)
    started = _start(client)
    _browser(client, seen, started, confirm=False)
    client.cookies.clear()  # another browser (or a cross-site form) knows id and code, not the cookie
    assert _confirm(client, started).status_code == 403
    assert _poll(client, started).status_code == 202


def test_unverified_email_is_not_linked(client, db, idp):
    seen, claims = idp
    _configure(client, db)
    ana = _vpn_user(db)
    del claims["email_verified"]
    started = _start(client)
    _browser(client, seen, started)
    assert _poll(client, started).status_code == 401
    db.refresh(ana)
    assert ana.oidc_subject is None


def test_email_match_does_not_replace_another_link(client, db, idp):
    seen, _ = idp
    _configure(client, db)
    ana = _vpn_user(db, oidc_subject=f"{ISSUER}|otra-cuenta")
    started = _start(client)
    _browser(client, seen, started)
    assert _poll(client, started).status_code == 401
    db.refresh(ana)
    assert ana.oidc_subject == f"{ISSUER}|otra-cuenta"


def test_other_sso_settings_keep_the_saved_panel_address(client, db, idp):
    root = _configure(client, db)
    cfg = db.query(ServerConfig).one()
    cfg.oidc_redirect_uri = "https://panel.corp.com/api/auth/oidc/callback"
    db.commit()
    _as(client, root)
    assert client.put("/api/system/sso", json={"oidc_client_autoprovision": False}).status_code == 200
    db.refresh(cfg)
    assert cfg.oidc_redirect_uri == "https://panel.corp.com/api/auth/oidc/callback"


def test_a_session_that_cannot_be_issued_fails_the_login(client, db, idp):
    """Approval turned on after the start, and the app sent no key: 400 once, then failed."""
    seen, _ = idp
    _configure(client, db)
    _vpn_user(db)
    started = _start(client)
    _browser(client, seen, started)
    cfg = db.query(ServerConfig).one()
    cfg.device_approval_required = True
    db.commit()
    r = _poll(client, started)
    assert r.status_code == 400 and "public_key" in r.json()["detail"]
    assert _poll(client, started).status_code == 401


def test_start_is_rate_limited(client, db, idp):
    _configure(client, db)
    codes = [client.post("/api/v1/client/sso/start", json={}).status_code for _ in range(11)]
    assert codes[:10] == [200] * 10 and codes[10] == 429


def test_confirm_refuses_another_site(client, db, idp):
    seen, _ = idp
    _configure(client, db)
    _vpn_user(db)
    started = _start(client)
    _browser(client, seen, started, confirm=False)
    r = client.post(f"/api/auth/oidc/client/{started['login_id']}/confirm", data={"code": started["user_code"]},
                    headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert _poll(client, started).status_code == 202
