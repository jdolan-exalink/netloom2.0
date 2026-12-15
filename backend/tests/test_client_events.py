"""Real-time client events: GET /api/v1/client/events (WebSocket)."""
import json
import logging
from datetime import datetime, timezone

import pytest
from starlette.websockets import WebSocketDisconnect

from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.models.user import User
from app.routers import client_events as events_router
from app.services import client_events, mesh_service, sync_service
from tests.conftest import postgres_only
from app.services.auth_service import CLIENT, DASHBOARD, create_access_token, revoke_all_user_tokens

URL = "/api/v1/client/events"


@pytest.fixture(autouse=True)
def no_wireguard(monkeypatch):
    from app.services import iptables_service, wg_service
    monkeypatch.setattr(wg_service, "apply_config", lambda *a, **k: None)
    monkeypatch.setattr(iptables_service, "apply_iptables_rules", lambda *a, **k: None)


@pytest.fixture
def lab(db):
    cfg = ServerConfig(private_key="s", public_key="spub", listen_port=51820, address="100.169.0.1/16",
                       endpoint="vpn.test", firewall_enabled=False, mesh_enabled=True)
    users = [User(username=f"user{i}", password_hash="unused", must_change_password=False) for i in range(2)]
    db.add_all([cfg, *users])
    db.flush()
    peers = [Peer(name=f"peer{i}", peer_type="roadwarrior", private_key=f"k{i}", public_key=f"pub{i}",
                  assigned_ip=f"100.169.0.{i + 10}/32", user_id=u.id) for i, u in enumerate(users)]
    db.add_all(peers)
    db.commit()
    sync_service.refresh_revisions(db)  # every device starts at its current revision
    tokens = [create_access_token(u.id, CLIENT) for u in users]
    return dict(cfg=cfg, users=users, peers=peers, tokens=tokens)


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _bump(db, peer):
    peer.config_revision = (peer.config_revision or 0) + 1
    db.commit()
    return peer.config_revision


def _reject_code(client, url, **kw):
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(url, **kw) as ws:
            ws.receive_json()
    return exc.value.code


def test_rejects_missing_bad_and_dashboard_tokens(client, lab):
    assert _reject_code(client, URL) == 4401
    assert _reject_code(client, URL + "?token=nope") == 4401
    assert _reject_code(client, URL, headers=_auth("nope")) == 4401
    dashboard = create_access_token(lab["users"][0].id, DASHBOARD)
    assert _reject_code(client, URL, headers=_auth(dashboard)) == 4401


def test_rejects_inactive_user_and_foreign_peer(client, db, lab):
    other_peer = lab["peers"][1].id
    assert _reject_code(client, f"{URL}?peer_id={other_peer}", headers=_auth(lab["tokens"][0])) == 4403
    lab["users"][0].is_active = False
    db.commit()
    assert _reject_code(client, URL, headers=_auth(lab["tokens"][0])) == 4401


def test_hello_then_config_changed_after_a_revision_bump(client, db, lab):
    peer = lab["peers"][0]
    with client.websocket_connect(URL, headers=_auth(lab["tokens"][0])) as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        assert hello["peers"] == [{"peer_id": peer.id, "revision": peer.config_revision}]
        assert hello["ping_interval"] == events_router.PING_INTERVAL
        # The real path: the server config changes -> refresh_revisions bumps every revision.
        lab["cfg"].endpoint = "vpn2.test"
        db.commit()
        sync_service.refresh_revisions(db)
        db.refresh(peer)
        assert ws.receive_json() == {"type": "config_changed", "peer_id": peer.id, "revision": peer.config_revision}


def test_token_in_query_string_works(client, db, lab):
    peer = lab["peers"][0]
    with client.websocket_connect(f"{URL}?token={lab['tokens'][0]}&peer_id={peer.id}") as ws:
        assert ws.receive_json()["type"] == "hello"
        rev = _bump(db, peer)
        assert ws.receive_json() == {"type": "config_changed", "peer_id": peer.id, "revision": rev}


def test_users_only_see_their_own_peers(client, db, lab):
    mine, theirs = lab["peers"]
    with client.websocket_connect(URL, headers=_auth(lab["tokens"][0])) as ws:
        ws.receive_json()  # hello
        _bump(db, theirs)  # another user's device: must not reach this socket
        rev = _bump(db, mine)
        # The first message is ours: the other user's change was never queued here.
        assert ws.receive_json() == {"type": "config_changed", "peer_id": mine.id, "revision": rev}


def test_rolled_back_changes_send_nothing(client, db, lab):
    peer = lab["peers"][0]
    with client.websocket_connect(URL, headers=_auth(lab["tokens"][0])) as ws:
        ws.receive_json()
        peer.config_revision = 99
        db.flush()
        db.rollback()
        rev = _bump(db, peer)
        assert ws.receive_json() == {"type": "config_changed", "peer_id": peer.id, "revision": rev}


def test_session_revoked_on_token_revocation_closes_the_socket(client, db, lab):
    with client.websocket_connect(URL, headers=_auth(lab["tokens"][0])) as ws:
        ws.receive_json()
        revoke_all_user_tokens(db, lab["users"][0].id)
        msg = ws.receive_json()
        assert msg["type"] == "session_revoked" and msg["peer_id"] is None
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4401


def test_session_revoked_when_the_device_is_revoked(client, db, lab):
    peer = lab["peers"][0]
    with client.websocket_connect(f"{URL}?peer_id={peer.id}", headers=_auth(lab["tokens"][0])) as ws:
        ws.receive_json()
        peer.revoked_at = datetime.now(timezone.utc)
        db.commit()
        assert ws.receive_json() == {"type": "session_revoked", "peer_id": peer.id, "reason": "device_revoked"}


def test_client_disconnect_is_not_a_revocation(client, db, lab):
    """A plain VPN disconnect keeps the socket: the next message is an ordinary event."""
    peer = lab["peers"][0]
    with client.websocket_connect(URL, headers=_auth(lab["tokens"][0])) as ws:
        ws.receive_json()
        assert client.post("/api/v1/client/disconnect", headers=_auth(lab["tokens"][0])).status_code == 200
        rev = _bump(db, peer)
        assert ws.receive_json() == {"type": "config_changed", "peer_id": peer.id, "revision": rev}


def test_revoked_sessions_cannot_reconnect_or_call_the_api(client, db, lab):
    token = lab["tokens"][0]
    revoke_all_user_tokens(db, lab["users"][0].id)
    assert _reject_code(client, URL, headers=_auth(token)) == 4401
    assert client.get("/api/v1/client/settings", headers=_auth(token)).status_code in (200,)  # public
    assert client.get("/api/v1/client/config/version", headers=_auth(token)).status_code == 401
    # A token issued after the revocation works.
    fresh = create_access_token(lab["users"][0].id, CLIENT)
    with client.websocket_connect(URL, headers=_auth(fresh)) as ws:
        assert ws.receive_json()["type"] == "hello"


def test_expired_token_closes_a_busy_socket(client, db, lab, monkeypatch):
    """Expiry is checked before each event, not only after an idle ping interval."""
    import time as _time

    peer = lab["peers"][0]
    with client.websocket_connect(URL, headers=_auth(lab["tokens"][0])) as ws:
        ws.receive_json()
        monkeypatch.setattr(events_router.time, "time", lambda: _time.monotonic() + 10 ** 10)
        _bump(db, peer)
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4401


def test_reassigned_device_is_revoked_for_the_old_owner(client, db, lab):
    peer = lab["peers"][0]
    with client.websocket_connect(f"{URL}?peer_id={peer.id}", headers=_auth(lab["tokens"][0])) as ws:
        ws.receive_json()
        peer.user_id = lab["users"][1].id
        db.commit()
        assert ws.receive_json() == {"type": "session_revoked", "peer_id": peer.id, "reason": "device_reassigned"}
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4401


def test_too_many_sockets_close_the_oldest(client, db, lab, monkeypatch):
    monkeypatch.setattr(client_events, "MAX_SOCKETS_PER_USER", 1)
    with client.websocket_connect(URL, headers=_auth(lab["tokens"][0])) as old:
        old.receive_json()
        with client.websocket_connect(URL, headers=_auth(lab["tokens"][0])) as new:
            new.receive_json()
            with pytest.raises(WebSocketDisconnect) as exc:
                old.receive_json()
            assert exc.value.code == 4408
            rev = _bump(db, lab["peers"][0])
            assert new.receive_json()["revision"] == rev


def test_events_of_an_uncommitted_transaction_do_not_leak(client, db, lab):
    pid = lab["peers"][0].id
    with client.websocket_connect(URL, headers=_auth(lab["tokens"][0])) as ws:
        ws.receive_json()
        client_events.emit(db, client_events.MESH_CHANGED, None)
        db.close()  # the transaction ends without a commit
        rev = _bump(db, db.get(Peer, pid))
        assert ws.receive_json() == {"type": "config_changed", "peer_id": pid, "revision": rev}


def test_no_mesh_hint_on_permission_change_with_mesh_off(client, db, lab):
    lab["cfg"].mesh_enabled = False
    db.commit()
    peer = lab["peers"][0]
    with client.websocket_connect(URL, headers=_auth(lab["tokens"][0])) as ws:
        ws.receive_json()
        sync_service.apply_permission_changes(db)
        rev = _bump(db, peer)
        msg = ws.receive_json()
        assert msg["type"] == "config_changed"


def test_mesh_changed_on_permission_change_and_new_candidates(client, db, lab):
    mine, theirs = lab["peers"]
    with client.websocket_connect(URL, headers=_auth(lab["tokens"][0])) as ws:
        ws.receive_json()
        sync_service.apply_permission_changes(db)
        assert ws.receive_json() == {"type": "mesh_changed", "peer_id": mine.id}
        # The other user's device publishes new candidates: mine may link to it.
        mesh_service.report_candidates(db, theirs, listen_port=51822, local_endpoints=["192.168.1.9:51822"])
        assert ws.receive_json() == {"type": "mesh_changed", "peer_id": mine.id}
        # Same candidates again: nothing new (the next message is the revision bump).
        mesh_service.report_candidates(db, theirs, listen_port=51822, local_endpoints=["192.168.1.9:51822"])
        rev = _bump(db, mine)
        assert ws.receive_json() == {"type": "config_changed", "peer_id": mine.id, "revision": rev}


def test_ping_keepalive(client, lab, monkeypatch):
    monkeypatch.setattr(events_router, "PING_INTERVAL", 0.05)
    with client.websocket_connect(URL, headers=_auth(lab["tokens"][0])) as ws:
        ws.receive_json()
        assert ws.receive_json()["type"] == "ping"


def test_settings_advertise_the_events_socket(client, lab):
    assert client.get("/api/v1/client/settings").json()["events"] == URL


def test_postgres_listener_skips_own_notifications():
    got = []
    listener = client_events._PgListener(engine=None, deliver=got.extend)
    ev = client_events.make_event("config_changed", 1, 2, revision=3)
    listener.on_payload(json.dumps({"origin": client_events.NODE_ID, "events": [ev]}))
    listener.on_payload("not json")
    assert got == []
    listener.on_payload(json.dumps({"origin": "another-node", "events": [ev]}))
    assert got == [ev]


def test_redaction_is_installed_on_uvicorn_loggers():
    import app.main  # noqa: F401
    from app.utils.log_redact import RedactTokens

    for name in ("uvicorn.error", "uvicorn.access"):
        assert any(isinstance(f, RedactTokens) for f in logging.getLogger(name).filters)


def test_query_tokens_are_redacted_from_logs():
    from app.utils.log_redact import RedactTokens

    record = logging.LogRecord("uvicorn.error", logging.INFO, __file__, 1, '%s - "WebSocket %s" [accepted]',
                               ("1.2.3.4:5", "/api/v1/client/events?token=eyJsecret.x.y&peer_id=3"), None)
    RedactTokens().filter(record)
    assert "eyJsecret" not in record.getMessage()
    assert "peer_id=3" in record.getMessage()


@postgres_only
def test_postgres_notify_reaches_other_nodes(db, lab):
    """A change committed on this node is NOTIFYed; another node's listener delivers it."""
    import threading

    from tests.conftest import engine

    got, arrived = [], threading.Event()

    def deliver(events):
        got.extend(events)
        arrived.set()

    listener = client_events._PgListener(engine, deliver)
    listener.node_id = "another-node"  # stands for a second replica (a node skips its own NOTIFYs)
    listener.KEEPALIVE = 0.2
    listener.start()
    try:
        assert listener.listening.wait(10)
        peer = lab["peers"][0]
        rev = _bump(db, peer)
        assert arrived.wait(10)
        assert got == [client_events.make_event("config_changed", peer.user_id, peer.id, revision=rev)]
    finally:
        listener.stop()
        listener.join(5)
