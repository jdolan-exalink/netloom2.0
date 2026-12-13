"""netloomctl (cli/netloomctl.py): parsing, output, and real calls through the FastAPI app."""
import importlib.util
import io
import json
import os
import pathlib

import pytest

from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services import api_token_service
from app.services.auth_service import hash_password

spec = importlib.util.spec_from_file_location(
    "netloomctl", pathlib.Path(__file__).resolve().parents[2] / "cli" / "netloomctl.py")
ctl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ctl)


@pytest.fixture(autouse=True)
def no_wireguard(monkeypatch):
    from app.services import sync_service, wg_service
    monkeypatch.setattr(wg_service, "apply_config", lambda *a, **k: None)
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: {})  # CI has no `wg` binary
    monkeypatch.setattr(wg_service, "is_interface_up", lambda: True)
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda *a, **k: None)


def testclient_transport(client):
    """Route netloomctl requests into the FastAPI TestClient (no cookies: pure bearer)."""
    def transport(method, path, headers, body):
        client.cookies.clear()
        r = client.request(method, path, headers=headers, content=body)
        return r.status_code, r.content
    return transport


@pytest.fixture
def token(client, db):
    db.add(ServerConfig(private_key="k", public_key="p", listen_port=51820, address="100.169.0.1/16", endpoint="vpn"))
    admin = User(username="root", password_hash=hash_password("secret123"), is_admin=True, must_change_password=False)
    db.add(admin)
    db.commit()
    return api_token_service.create_token(db, admin.id, "cli", None)[1]


def run(client, token, *argv):
    out, err = io.StringIO(), io.StringIO()
    code = ctl.main(list(argv), transport=testclient_transport(client), env={"NETLOOM_TOKEN": token},
                    stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def _add_peer(client, token, name):
    r = client.post("/api/peers/roadwarrior", json={"name": name}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 201, r.text
    return r.json()


# ── parsing / formatting (no server) ────────────────────────────────────────

def test_usage_errors_exit_2():
    err = io.StringIO()
    assert ctl.main([], transport=lambda *a: (200, b"[]"), env={}, stderr=err) == 2
    assert ctl.main(["peers"], transport=lambda *a: (200, b"[]"), env={}, stderr=err) == 2
    assert ctl.main(["peers", "frob"], transport=lambda *a: (200, b"[]"), env={}, stderr=err) == 2
    assert ctl.main(["enroll", "create"], transport=lambda *a: (200, b"{}"), env={}, stderr=err) == 2


def test_missing_url_or_token_is_usage_error():
    err = io.StringIO()
    assert ctl.main(["peers", "list"], env={}, stderr=err) == 2 and "NETLOOM_URL" in err.getvalue()
    err = io.StringIO()
    assert ctl.main(["peers", "list"], transport=lambda *a: (200, b"[]"), env={}, stderr=err) == 2
    assert "NETLOOM_TOKEN" in err.getvalue()


def test_bad_url_is_usage_error():
    err = io.StringIO()
    assert ctl.main(["--url", "vpn.example", "peers", "list"], env={"NETLOOM_TOKEN": "nlt_x"}, stderr=err) == 2


def test_api_error_prints_detail_and_exits_1():
    seen = {}

    def transport(method, path, headers, body):
        seen.update(headers)
        return 403, json.dumps({"detail": "Admin privileges required"}).encode()

    err = io.StringIO()
    assert ctl.main(["users", "list"], transport=transport, env={"NETLOOM_TOKEN": "nlt_abc"}, stderr=err) == 1
    assert "403" in err.getvalue() and "Admin privileges required" in err.getvalue()
    assert seen["Authorization"] == "Bearer nlt_abc"


def test_validation_errors_are_readable():
    raw = json.dumps({"detail": [{"loc": ["body", "name"], "msg": "field required"}]}).encode()
    assert ctl._detail(raw) == "name: field required"


def test_table_formatting():
    text = ctl.format_table([{"id": 1, "name": "ana", "ok": True, "when": "2026-12-13T10:20:30.123", "x": None}],
                            [("ID", "id"), ("NAME", "name"), ("OK", "ok"), ("WHEN", "when"), ("X", "x")])
    header, row = text.splitlines()
    assert header.split() == ["ID", "NAME", "OK", "WHEN", "X"]
    assert row.split() == ["1", "ana", "yes", "2026-12-13", "10:20", "-"]
    assert ctl.format_table([], [("ID", "id")]) == "(none)"


def test_enroll_payload_mapping():
    p = ctl.build_parser()
    body = ctl.enroll_payload(p.parse_args(["enroll", "create", "--name", "srv"]))
    assert body["reusable"] is False and body["expires_in_hours"] == 24
    body = ctl.enroll_payload(p.parse_args(["enroll", "create", "--name", "srv", "--uses", "5", "--days", "7"]))
    assert body["reusable"] is True and body["max_uses"] == 5 and body["expires_in_hours"] == 168
    body = ctl.enroll_payload(p.parse_args(["enroll", "create", "--name", "srv", "--uses", "0", "--days", "0"]))
    assert body["reusable"] is True and body["max_uses"] is None and body["expires_in_hours"] is None


def test_env_and_flags_build_the_transport(monkeypatch):
    made = {}

    class FakeTransport:
        def __init__(self, url, cert_sha256="", insecure=False):
            made.update(url=url, pin=cert_sha256, insecure=insecure)

        def __call__(self, method, path, headers, body):
            return 200, b"[]"

    monkeypatch.setattr(ctl, "HttpTransport", FakeTransport)
    env = {"NETLOOM_URL": "https://vpn:7776", "NETLOOM_TOKEN": "nlt_x", "NETLOOM_CERT_SHA256": "AB:CD",
           "NETLOOM_INSECURE": "1"}
    assert ctl.main(["groups", "list"], env=env, stdout=io.StringIO()) == 0
    assert made == {"url": "https://vpn:7776", "pin": "AB:CD", "insecure": True}
    assert ctl.main(["--url", "http://other", "groups", "list"], env=env, stdout=io.StringIO()) == 0
    assert made["url"] == "http://other"


def test_http_transport_parses_url_prefix_and_pin():
    t = ctl.HttpTransport("https://vpn.example:7776/base/", cert_sha256="AB:CD:EF")
    assert (t.scheme, t.host, t.port, t.prefix, t.pin) == ("https", "vpn.example", 7776, "/base", "abcdef")
    assert t.ctx.verify_mode == ctl.ssl.CERT_NONE  # the pin replaces CA validation


# ── against the real API ────────────────────────────────────────────────────

def test_status(client, token):
    code, out, err = run(client, token, "--json", "status")
    assert code == 0, err
    data = json.loads(out)
    assert data["status"] == "ok" and data["user"] == "root" and data["admin"] is True


def test_peers_list_show_and_json(client, token):
    _add_peer(client, token, "laptop-ana")
    code, out, err = run(client, token, "peers", "list")
    assert code == 0, err
    assert out.splitlines()[0].split()[:3] == ["ID", "NAME", "TYPE"] and "laptop-ana" in out
    code, out, _ = run(client, token, "--json", "peers", "list")
    assert [p["name"] for p in json.loads(out)] == ["laptop-ana"]
    code, out, _ = run(client, token, "peers", "show", "LAPTOP-ana")
    assert code == 0 and "assigned_ip" in out and "laptop-ana" in out
    code, _, err = run(client, token, "peers", "show", "nope")
    assert code == 1 and "no peer named" in err


def test_peers_disable_enable(client, db, token):
    peer = _add_peer(client, token, "pc")
    code, out, err = run(client, token, "peers", "disable", "pc")
    assert code == 0 and "disabled" in out, err
    assert db.get(Peer, peer["id"]).is_enabled is False
    code, out, _ = run(client, token, "peers", "disable", str(peer["id"]))
    assert code == 0 and "already disabled" in out
    code, out, _ = run(client, token, "peers", "enable", "pc")
    assert code == 0 and db.get(Peer, peer["id"]).is_enabled is True


def test_peers_delete_needs_yes_without_a_terminal(client, db, token, monkeypatch):
    peer = _add_peer(client, token, "old")
    monkeypatch.setattr(ctl.sys, "stdin", io.StringIO())  # not a tty
    code, _, err = run(client, token, "peers", "delete", "old")
    assert code == 2 and "--yes" in err
    assert db.get(Peer, peer["id"]) is not None
    code, _, err = run(client, token, "peers", "delete", "old", "--yes")
    assert code == 0, err
    db.expire_all()
    assert db.get(Peer, peer["id"]) is None


def test_peers_config_to_file(client, token, tmp_path):
    _add_peer(client, token, "phone")
    dest = tmp_path / "phone.conf"
    code, _, err = run(client, token, "peers", "config", "phone", "-o", str(dest))
    assert code == 0, err
    text = dest.read_text()
    assert "[Interface]" in text and "PrivateKey" in text
    assert os.stat(dest).st_mode & 0o777 == 0o600


def test_lists(client, token):
    for group, header in (("users", "USERNAME"), ("networks", "SUBNET"), ("groups", "MEMBERS")):
        code, out, err = run(client, token, group, "list")
        assert code == 0, err
        assert header in out or out.strip() == "(none)"
    code, out, _ = run(client, token, "users", "list")
    assert "root" in out


def test_enroll_create_and_list(client, token):
    code, out, err = run(client, token, "enroll", "create", "--name", "servidores", "--uses", "3", "--days", "2")
    assert code == 0, err
    assert "nlek_" in out
    code, out, _ = run(client, token, "--json", "enroll", "list")
    keys = json.loads(out)
    assert keys[0]["name"] == "servidores" and keys[0]["max_uses"] == 3 and "key" not in keys[0]


def test_tokens_create_list_revoke(client, token):
    code, out, err = run(client, token, "--json", "tokens", "create", "--name", "backup", "--days", "30")
    assert code == 0, err
    created = json.loads(out)
    assert created["token"].startswith("nlt_")
    code, out, _ = run(client, token, "tokens", "list")
    assert "backup" in out and created["token"] not in out
    code, out, _ = run(client, token, "tokens", "revoke", str(created["id"]))
    assert code == 0 and "revoked" in out
    code, _, err = run(client, created["token"], "tokens", "list")
    assert code == 1 and "401" in err
