"""Reference agent state machine: direct when handshakes arrive, hub fallback otherwise."""
import importlib.util
import pathlib

import pytest

spec = importlib.util.spec_from_file_location(
    "agent", pathlib.Path(__file__).resolve().parents[2] / "agent" / "netloom_mesh_agent.py")
agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent)

PEER = {"peer_id": 2, "name": "beto", "public_key": "kb", "tunnel_ip": "100.169.0.12",
        "endpoints": ["198.51.100.7:40002", "192.168.1.2:51822"], "persistent_keepalive": 5}


@pytest.fixture
def fake(monkeypatch):
    calls, hs, clock = [], {}, [1000.0]
    monkeypatch.setattr(agent, "sh", lambda *a, **k: calls.append(a) or "")
    monkeypatch.setattr(agent, "handshakes", lambda: dict(hs))
    monkeypatch.setattr(agent.time, "time", lambda: clock[0])
    return calls, hs, clock


def _routes(calls):
    return [c[c.index("allowed-ips") + 1] for c in calls if "allowed-ips" in c]


def test_probing_never_steals_traffic_from_the_hub(fake):
    """While trying a direct path the peer has no AllowedIPs, so traffic keeps going via the hub."""
    calls, hs, clock = fake
    m = agent.Mesh()
    m.reconcile([PEER])
    assert _routes(calls) == [""]


def test_handshake_makes_it_direct_and_routes_the_peer(fake):
    calls, hs, clock = fake
    m = agent.Mesh()
    assert m.reconcile([PEER]) == ([], [])
    hs["kb"] = int(clock[0])
    assert m.reconcile([PEER]) == ([2], [])
    assert _routes(calls)[-1] == "100.169.0.12/32"


def test_tries_each_endpoint_then_falls_back_to_hub(fake):
    calls, hs, clock = fake
    m = agent.Mesh()
    m.reconcile([PEER])
    clock[0] += 25
    m.reconcile([PEER])
    assert any("192.168.1.2:51822" in c for c in calls)
    clock[0] += 25
    assert m.reconcile([PEER]) == ([], [2])
    assert any("remove" in c for c in calls)


def test_peer_no_longer_allowed_is_removed(fake):
    calls, hs, clock = fake
    m = agent.Mesh()
    m.reconcile([PEER])
    calls.clear()
    m.reconcile([])
    assert any("remove" in c for c in calls)


# ── Robustness (PR 6) ────────────────────────────────────────────────────────

def test_new_key_removes_the_old_wireguard_peer(fake):
    calls, hs, clock = fake
    m = agent.Mesh()
    m.reconcile([PEER])
    calls.clear()
    m.reconcile([dict(PEER, public_key="kb2")])
    removed = [c for c in calls if "remove" in c]
    assert removed and removed[0][4] == "kb"
    assert any("kb2" in c for c in calls)


def test_full_tunnel_never_puts_the_default_route_in_the_main_table():
    plan = agent.routing_plan(["0.0.0.0/0", "10.10.10.0/24"])
    assert ("ip", "route", "replace", "10.10.10.0/24", "dev", agent.IFACE) in plan
    assert not any(c[:4] == ("ip", "route", "replace", "0.0.0.0/0") for c in plan)
    assert ("wg", "set", agent.IFACE, "fwmark", str(agent.FWMARK)) in plan
    assert any("suppress_prefixlength" in c for c in plan)
    assert any(c[:6] == ("ip", "-4", "rule", "add", "not", "fwmark") for c in plan)


def test_split_tunnel_needs_no_policy_routing():
    plan = agent.routing_plan(["10.10.10.0/24", "100.169.0.0/16"])
    assert all(c[:3] == ("ip", "route", "replace") for c in plan)


class FakeSock:
    def __init__(self, der):
        self.der = der

    def getpeercert(self, binary_form=False):
        return self.der


def _fake_https(monkeypatch, der, responses):
    sent = []

    class Conn:
        def __init__(self, *a, **k):
            self.sock = None

        def connect(self):
            self.sock = FakeSock(der)

        def request(self, method, path, body=None, headers=None):
            sent.append((method, path, body, headers))

        def getresponse(self):
            status, payload = responses.pop(0)

            class R:
                pass
            r = R()
            r.status = status
            r.read = lambda: agent.json.dumps(payload).encode()
            return r

        def close(self):
            pass

    monkeypatch.setattr(agent.http.client, "HTTPSConnection", Conn)
    return sent


def test_pin_is_checked_before_the_password_is_sent(monkeypatch):
    monkeypatch.setenv("NETLOOM_CERT_SHA256", "aa" * 32)
    monkeypatch.setenv("NETLOOM_USER", "ana")
    monkeypatch.setenv("NETLOOM_PASSWORD", "secreta")
    sent = _fake_https(monkeypatch, b"attacker-cert", [(200, {"access_token": "t"})])
    api = agent.Api("https://vpn.test:7772/api/v1/client")
    with pytest.raises(agent.PinMismatch):
        api.login()
    assert sent == []  # nothing, not even the request line, went to the wrong server


def test_matching_pin_lets_the_call_through(monkeypatch):
    der = b"server-cert"
    monkeypatch.setenv("NETLOOM_CERT_SHA256", agent.hashlib.sha256(der).hexdigest())
    sent = _fake_https(monkeypatch, der, [(200, {"current_revision": 3})])
    api = agent.Api("https://vpn.test:7772/api/v1/client")
    assert api.call("GET", "/config/version") == {"current_revision": 3}
    assert sent[0][1] == "/api/v1/client/config/version"


def test_expired_token_is_renewed_with_the_refresh_token(monkeypatch):
    monkeypatch.delenv("NETLOOM_CERT_SHA256", raising=False)
    sent = _fake_https(monkeypatch, b"", [
        (401, {"detail": "expired"}),
        (200, {"access_token": "t2", "refresh_token": "r2"}),
        (200, {"current_revision": 3}),
    ])
    api = agent.Api("https://vpn.test:7772/api/v1/client")
    api.token, api.refresh_token = "t1", "r1"
    assert api.authed("GET", "/config/version") == {"current_revision": 3}
    assert [s[1] for s in sent] == ["/api/v1/client/config/version", "/api/v1/client/refresh",
                                    "/api/v1/client/config/version"]
    assert (api.token, api.refresh_token) == ("t2", "r2")


def test_login_conflict_is_retried_not_fatal(monkeypatch):
    monkeypatch.setenv("NETLOOM_USER", "ana")
    monkeypatch.setenv("NETLOOM_PASSWORD", "secreta")
    _fake_https(monkeypatch, b"", [(409, {"detail": "active"}), (200, {"access_token": "t", "refresh_token": "r"})])
    waits = []
    api = agent.Api("https://vpn.test:7772/api/v1/client")
    agent.login_until_ok(api, sleep=waits.append)
    assert waits == [30] and api.token == "t"



def test_enrollment_key_joins_once_then_the_saved_session_is_used(monkeypatch, tmp_path):
    state = tmp_path / "netloom" / "agent.json"
    monkeypatch.setattr(agent, "STATE_PATH", str(state))
    monkeypatch.delenv("NETLOOM_USER", raising=False)
    monkeypatch.setenv("NETLOOM_ENROLL_KEY", "nlek_secret")
    sent = _fake_https(monkeypatch, b"", [(201, {"access_token": "t1", "refresh_token": "r1"})])
    api = agent.Api("https://vpn.test:7772/api/v1/client")
    api.login()
    assert sent[0][1] == "/api/v1/client/enroll"
    assert agent.json.loads(sent[0][2])["key"] == "nlek_secret"
    assert agent.json.loads(state.read_text()) == {"refresh_token": "r1"}
    assert state.stat().st_mode & 0o777 == 0o600

    # Restart: the saved session renews; the key is not sent again.
    sent2 = _fake_https(monkeypatch, b"", [(200, {"access_token": "t2", "refresh_token": "r2"})])
    api2 = agent.Api("https://vpn.test:7772/api/v1/client")
    api2.login()
    assert [s[1] for s in sent2] == ["/api/v1/client/refresh"]
    assert agent.json.loads(state.read_text()) == {"refresh_token": "r2"}


def test_dead_saved_session_falls_back_to_the_key(monkeypatch, tmp_path):
    state = tmp_path / "agent.json"
    state.write_text('{"refresh_token": "old"}')
    monkeypatch.setattr(agent, "STATE_PATH", str(state))
    monkeypatch.delenv("NETLOOM_USER", raising=False)
    monkeypatch.setenv("NETLOOM_ENROLL_KEY", "nlek_secret")
    sent = _fake_https(monkeypatch, b"", [(401, {"detail": "expired"}), (201, {"access_token": "t", "refresh_token": "r"})])
    api = agent.Api("https://vpn.test:7772/api/v1/client")
    api.login()
    assert [s[1] for s in sent] == ["/api/v1/client/refresh", "/api/v1/client/enroll"]


def test_password_agents_do_not_write_a_session_file(monkeypatch, tmp_path):
    state = tmp_path / "agent.json"
    monkeypatch.setattr(agent, "STATE_PATH", str(state))
    monkeypatch.delenv("NETLOOM_ENROLL_KEY", raising=False)
    monkeypatch.setenv("NETLOOM_USER", "ana")
    monkeypatch.setenv("NETLOOM_PASSWORD", "secreta")
    _fake_https(monkeypatch, b"", [(200, {"access_token": "t", "refresh_token": "r"})])
    agent.Api("https://vpn.test:7772/api/v1/client").login()
    assert not state.exists()


@pytest.fixture
def fake_wg(monkeypatch):
    """wg genkey / pubkey without the binary: pubkey = "pub-" + private."""
    n = [0]

    def sh(*args, input=None, check=True):
        if args[:2] == ("wg", "genkey"):
            n[0] += 1
            return f"priv{n[0]}\n"
        if args[:2] == ("wg", "pubkey"):
            return f"pub-{input.strip()}\n"
        return ""
    monkeypatch.setattr(agent, "sh", sh)


def test_keystore_creates_a_private_key_file_once(tmp_path, fake_wg):
    path = tmp_path / "k" / "private.key"
    ks = agent.KeyStore(str(path))
    ks.load_or_create()
    assert (ks.private, ks.public) == ("priv1", "pub-priv1")
    assert path.read_text().strip() == "priv1" and path.stat().st_mode & 0o777 == 0o600
    again = agent.KeyStore(str(path))
    again.load_or_create()
    assert again.private == "priv1"  # reused, not regenerated


def test_login_sends_only_the_public_key(monkeypatch, tmp_path):
    monkeypatch.setattr(agent, "STATE_PATH", str(tmp_path / "agent.json"))
    monkeypatch.delenv("NETLOOM_ENROLL_KEY", raising=False)
    monkeypatch.setenv("NETLOOM_USER", "ana")
    monkeypatch.setenv("NETLOOM_PASSWORD", "secreta")
    sent = _fake_https(monkeypatch, b"", [(200, {"access_token": "t", "refresh_token": "r"})])
    api = agent.Api("https://vpn.test:7772/api/v1/client")
    api.public_key = "pub-xyz"
    api.login()
    body = agent.json.loads(sent[0][2])
    assert body["public_key"] == "pub-xyz" and "private_key" not in body


def test_config_without_private_key_uses_the_local_one(fake_wg, tmp_path, monkeypatch):
    ks = agent.KeyStore(str(tmp_path / "private.key"))
    ks.load_or_create()
    applied = []
    monkeypatch.setattr(agent, "apply_config", lambda old, new: applied.append(new))

    class Api:
        def authed(self, method, path, body=None):
            return {**CFG, "peer": {**CFG["peer"], "private_key": None}}
    a = agent.Agent(Api(), ks)
    a.sync_config()
    assert applied[0]["peer"]["private_key"] == "priv1"


def test_rotation_swaps_the_key_only_after_the_server_accepts(fake_wg, tmp_path):
    path = tmp_path / "private.key"
    ks = agent.KeyStore(str(path))
    ks.load_or_create()

    class Api:
        public_key = ""

        def __init__(self, ok):
            self.ok, self.sent = ok, []

        def authed(self, method, path, body=None):
            self.sent.append((path, body))
            if not self.ok:
                raise agent.ApiError(400, "nope")

    refused = Api(ok=False)
    assert ks.rotate(refused) is False
    assert path.read_text().strip() == "priv1" and not (tmp_path / "private.key.new").exists()

    accepted = Api(ok=True)
    assert ks.rotate(accepted) is True
    assert accepted.sent == [("/rotate-key", {"public_key": "pub-priv3"})]
    assert path.read_text().strip() == "priv3" and accepted.public_key == "pub-priv3"


def test_rotation_happens_when_the_key_is_old(fake_wg, tmp_path, monkeypatch):
    ks = agent.KeyStore(str(tmp_path / "private.key"))
    ks.load_or_create()
    monkeypatch.setattr(agent, "ROTATE_DAYS", 30)
    calls = []
    monkeypatch.setattr(ks, "rotate", lambda api: calls.append(api) or True)
    a = agent.Agent(object(), ks)
    a.cfg = {"x": 1}
    a.maybe_rotate(now=agent.time.time() + 10 * 86400)
    assert calls == [] and a.cfg == {"x": 1}
    a.maybe_rotate(now=agent.time.time() + 31 * 86400)
    assert len(calls) == 1 and a.cfg is None

CFG = {
    "revision": 1,
    "metadata": {"peer_id": 7},
    "peer": {"private_key": "priv", "address": "100.169.0.7/32"},
    "server": {"public_key": "hub", "endpoint": "vpn.test", "listen_port": 51820},
    "interface": {"allowed_ips": ["100.169.0.0/16"]},
}


class FakeApi:
    def __init__(self, configs):
        self.configs = list(configs)
        self.calls = []

    def authed(self, method, path, body=None):
        self.calls.append(path)
        if path == "/config/version":
            return {"current_revision": self.configs[0]["revision"]}
        if path == "/config":
            return self.configs[0]
        return None


def test_config_is_reloaded_when_the_revision_changes(monkeypatch):
    applied = []
    monkeypatch.setattr(agent, "apply_config", lambda old, new: applied.append((old and old["revision"], new["revision"])))
    api = FakeApi([CFG])
    a = agent.Agent(api)
    a.sync_config()
    a.sync_config()  # same revision: only the cheap version check
    assert applied == [(None, 1)]
    assert api.calls == ["/config", "/config/version"]
    api.configs = [dict(CFG, revision=2, interface={"allowed_ips": ["100.169.0.0/16", "10.10.10.0/24"]})]
    a.sync_config()
    assert applied == [(None, 1), (1, 2)]


def test_only_routes_change_when_the_key_and_hub_stay(monkeypatch):
    done = []
    monkeypatch.setattr(agent, "setup_interface", lambda cfg: done.append("rebuild"))
    monkeypatch.setattr(agent, "update_routes", lambda old, new: done.append("routes"))
    agent.apply_config(CFG, dict(CFG, interface={"allowed_ips": ["0.0.0.0/0"]}))
    agent.apply_config(CFG, dict(CFG, peer={"private_key": "rotated", "address": "100.169.0.7/32"}))
    assert done == ["routes", "rebuild"]



# ── Local firewall (nftables) ────────────────────────────────────────────────

FW_PEERS = [
    {"tunnel_ip": "100.169.0.13", "inbound": {"all": False, "rules": [
        {"protocol": "tcp", "port_start": 22, "port_end": 22},
        {"protocol": "udp", "port_start": 5000, "port_end": 5010}]}},
    {"tunnel_ip": "100.169.0.12", "inbound": {"all": True, "rules": []}},
    {"tunnel_ip": "100.169.0.14", "inbound": {"all": False, "rules": []}},
]


def test_firewall_script_enforces_inbound_per_peer():
    script = agent.firewall_script(FW_PEERS, iface="wg0")
    lines = [line.strip() for line in script.splitlines()]
    assert lines[:3] == ["table inet netloom {}", "delete table inet netloom", "table inet netloom {"]
    assert 'iifname "wg0" ct state established,related accept' in lines
    assert 'iifname "wg0" ip saddr 100.169.0.12 accept' in lines
    assert 'iifname "wg0" ip saddr 100.169.0.13 tcp dport 22 accept' in lines
    assert 'iifname "wg0" ip saddr 100.169.0.13 udp dport 5000-5010 accept' in lines
    assert 'iifname "wg0" ip saddr 100.169.0.13 drop' in lines
    assert 'iifname "wg0" ip saddr 100.169.0.14 drop' in lines
    # Ports before the drop for the same source.
    assert lines.index('iifname "wg0" ip saddr 100.169.0.13 tcp dport 22 accept') < lines.index('iifname "wg0" ip saddr 100.169.0.13 drop')


def test_firewall_script_rejects_hostile_values():
    with pytest.raises(ValueError):
        agent.firewall_script([{"tunnel_ip": "1.2.3.4; flush ruleset", "inbound": {"all": True}}])
    script = agent.firewall_script([{"tunnel_ip": "100.169.0.13", "inbound": {"all": False, "rules": [
        {"protocol": "tcp; flush ruleset", "port_start": 22, "port_end": 22},
        {"protocol": "tcp", "port_start": 0, "port_end": 70000}]}}])
    assert "flush" not in script and "dport" not in script


def test_local_firewall_applies_only_on_change_and_reports_capability(monkeypatch):
    cmds = []
    monkeypatch.setattr(agent, "sh", lambda *a, input=None, check=True: cmds.append((a, input)) or "")
    monkeypatch.setattr(agent.shutil, "which", lambda name: "/usr/sbin/nft")
    monkeypatch.delenv("NETLOOM_LOCAL_FIREWALL", raising=False)
    fw = agent.LocalFirewall()
    assert fw.enabled
    fw.apply(FW_PEERS)
    fw.apply(FW_PEERS)
    assert len(cmds) == 1 and cmds[0][0] == ("nft", "-f", "-")
    fw.teardown()
    assert cmds[-1][0] == ("nft", "delete", "table", "inet", "netloom")


def test_local_firewall_off_without_nft_or_by_env(monkeypatch):
    monkeypatch.setattr(agent.shutil, "which", lambda name: None)
    assert not agent.LocalFirewall().enabled
    monkeypatch.setattr(agent.shutil, "which", lambda name: "/usr/sbin/nft")
    monkeypatch.setenv("NETLOOM_LOCAL_FIREWALL", "0")
    assert not agent.LocalFirewall().enabled


def test_failed_nft_disables_filtering_and_drops_port_limited_links(monkeypatch):
    def sh(*a, input=None, check=True):
        if a[0] == "nft":
            raise RuntimeError("nft: syntax error")
        return ""
    monkeypatch.setattr(agent, "sh", sh)
    monkeypatch.setattr(agent.shutil, "which", lambda name: "/usr/sbin/nft")
    monkeypatch.delenv("NETLOOM_LOCAL_FIREWALL", raising=False)

    sent = []

    class Api:
        def authed(self, method, path, body=None):
            sent.append((path, body))
            if path.startswith("/mesh?"):
                return {"enabled": True, "peers": [dict(p, peer_id=i, public_key=f"k{i}", name=f"p{i}", endpoints=[], persistent_keepalive=5)
                                                   for i, p in enumerate(FW_PEERS)]}
            return {}

    a = agent.Agent(Api())
    a.cfg = {"revision": 1, "metadata": {"peer_id": 7}}
    a.sync_config = lambda: None
    offered = []
    a.mesh.reconcile = lambda peers: (offered.extend(peers), ([], []))[1]
    a.tick()
    assert sent[1][1]["firewall"] is True  # reported before the failure
    assert not a.firewall.enabled
    assert [p["tunnel_ip"] for p in offered] == ["100.169.0.12"]  # only the fully-open peer
