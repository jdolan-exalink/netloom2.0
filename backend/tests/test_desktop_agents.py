"""Windows / macOS agents (hub only): platform backends, installers and their download routes."""
import importlib.util
import pathlib
import subprocess

import pytest

from app.models.server_config import ServerConfig
from app.models.user import User
from app.services.auth_service import create_access_token, hash_password

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("agent_desktop", ROOT / "agent" / "netloom_mesh_agent.py")
agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent)

PRIV = "yAnz5TF+lXXJte14tji3zlMNq+hd2rYUIgJBgB3fBmk="
HUB = "HIgo9xNzJMWLKASShiTqIybxZ0U3wGLiUeJ1PKf8ykw="
CFG = {
    "revision": 4,
    "metadata": {"peer_id": 7, "exit_node": False},
    "peer": {"private_key": PRIV, "address": "100.169.0.7/32"},
    "server": {"public_key": HUB, "endpoint": "vpn.example.com", "listen_port": 51820},
    "interface": {"allowed_ips": ["100.169.0.0/16", "10.10.10.0/24"], "dns": "100.169.0.1, bad;value"},
}
CONF = """[Interface]
PrivateKey = yAnz5TF+lXXJte14tji3zlMNq+hd2rYUIgJBgB3fBmk=
Address = 100.169.0.7/32
DNS = 100.169.0.1

[Peer]
PublicKey = HIgo9xNzJMWLKASShiTqIybxZ0U3wGLiUeJ1PKf8ykw=
Endpoint = vpn.example.com:51820
AllowedIPs = 100.169.0.0/16, 10.10.10.0/24
PersistentKeepalive = 25
"""


class Runner:
    """Fake `sh`: records commands, answers from a dict keyed by the first args."""

    def __init__(self, answers=None, fail=None):
        self.calls, self.answers, self.fail = [], answers or {}, fail or {}

    def __call__(self, *args, input=None, check=True):
        self.calls.append(args)
        if self.fail.get(args[:2], 0) > 0:
            self.fail[args[:2]] -= 1
            if check:
                raise RuntimeError("busy")
        for prefix, out in self.answers.items():
            if args[: len(prefix)] == prefix:
                return out
        return ""


# ── Platform selection and paths ─────────────────────────────────────────────

@pytest.mark.parametrize("plat,name", [("linux", "linux"), ("win32", "windows"), ("darwin", "macos"), ("freebsd14", "linux")])
def test_platform_name(plat, name):
    assert agent.platform_name(plat) == name


def test_platform_follows_sys_platform(monkeypatch):
    monkeypatch.setattr(agent.sys, "platform", "win32")
    assert agent.platform_name() == "windows"
    assert isinstance(agent.current_platform(), agent.WindowsPlatform)
    monkeypatch.setattr(agent.sys, "platform", "darwin")
    assert isinstance(agent.current_platform(), agent.MacPlatform)
    monkeypatch.setattr(agent.sys, "platform", "linux")
    assert isinstance(agent.current_platform(), agent.LinuxPlatform)


def test_linux_agent_keeps_the_full_feature_set():
    a = agent.Agent(object())
    assert isinstance(a.platform, agent.LinuxPlatform) and not a.platform.hub_only
    assert agent.STATE_PATH == "/var/lib/netloom/agent.json"  # unchanged default on Linux


def test_state_dirs():
    assert agent.state_dir("windows", {"ProgramData": r"D:\PD"}) == r"D:\PD\NetLoom"
    assert agent.state_dir("windows", {}) == r"C:\ProgramData\NetLoom"
    assert agent.state_dir("macos", {}) == "/Library/Application Support/NetLoom"
    assert agent.state_dir("linux", {}) == "/var/lib/netloom"


def test_windows_paths_default_to_program_files_and_programdata():
    p = agent.WindowsPlatform(env={"ProgramData": r"C:\ProgramData", "ProgramFiles": r"C:\Program Files"})
    assert p.wireguard == r"C:\Program Files\WireGuard\wireguard.exe"
    assert p.wg == r"C:\Program Files\WireGuard\wg.exe"
    assert p.conf_path == r"C:\ProgramData\NetLoom\netloom.conf"
    p2 = agent.WindowsPlatform(env={"NETLOOM_WG_DIR": r"E:\WG"})
    assert p2.wg == r"E:\WG\wg.exe"


def test_macos_detects_apple_silicon_or_intel_prefix():
    arm = agent.MacPlatform(env={}, isdir=lambda d: d == "/opt/homebrew", which=lambda n: None)
    assert arm.conf_path == "/opt/homebrew/etc/wireguard/netloom.conf"
    assert (arm.wg, arm.wg_quick) == ("/opt/homebrew/bin/wg", "/opt/homebrew/bin/wg-quick")
    intel = agent.MacPlatform(env={}, isdir=lambda d: False, which=lambda n: None)
    assert intel.conf_path == "/usr/local/etc/wireguard/netloom.conf"
    assert intel.wg == "/usr/local/bin/wg"


def test_env_file_fills_only_missing_netloom_variables(tmp_path):
    f = tmp_path / "agent.env"
    f.write_text("\ufeffNETLOOM_URL=https://vpn.test:7772\n# comment\nNETLOOM_ENROLL_KEY='nlek_abc'\nPATH=/evil\nNETLOOM_IFACE=keep\n",
                 encoding="utf-8")
    env = {"NETLOOM_IFACE": "mine"}
    assert agent.load_env_file(str(f), env) == 2
    assert env == {"NETLOOM_IFACE": "mine", "NETLOOM_URL": "https://vpn.test:7772", "NETLOOM_ENROLL_KEY": "nlek_abc"}
    assert agent.load_env_file(str(tmp_path / "missing"), env) == 0


# ── wg-quick style config ────────────────────────────────────────────────────

def test_render_wg_conf():
    assert agent.render_wg_conf(CFG) == CONF


def test_render_wg_conf_brackets_ipv6_and_omits_empty_dns():
    cfg = {**CFG, "server": {**CFG["server"], "endpoint": "2001:db8::1"}, "interface": {"allowed_ips": ["0.0.0.0/0"]}}
    text = agent.render_wg_conf(cfg)
    assert "Endpoint = [2001:db8::1]:51820" in text and "DNS" not in text and "AllowedIPs = 0.0.0.0/0" in text


@pytest.mark.parametrize("patch", [
    {"peer": {"private_key": PRIV + "\nPostUp = calc.exe", "address": "100.169.0.7/32"}},
    {"peer": {"private_key": PRIV, "address": "100.169.0.7/32\nPostUp = x"}},
    {"server": {"public_key": HUB, "endpoint": "vpn.test\nPostUp = x", "listen_port": 51820}},
    {"server": {"public_key": "short", "endpoint": "vpn.test", "listen_port": 51820}},
    {"server": {"public_key": HUB, "endpoint": "vpn.test", "listen_port": 70000}},
    {"interface": {"allowed_ips": ["10.0.0.0/8\nPostUp = x"]}},
])
def test_render_wg_conf_rejects_hostile_values(patch):
    with pytest.raises(ValueError):
        agent.render_wg_conf({**CFG, **patch})


# ── Windows ──────────────────────────────────────────────────────────────────

def _windows(tmp_path, **kw):
    run = Runner(**kw)
    p = agent.WindowsPlatform(env={"ProgramFiles": r"C:\Program Files", "ProgramData": r"C:\ProgramData"},
                              run=run, sleep=lambda s: None)
    p.conf_path = str(tmp_path / "NetLoom" / "netloom.conf")
    return p, run


def test_windows_installs_the_tunnel_service_with_a_restricted_conf(tmp_path):
    p, run = _windows(tmp_path)
    p.apply_config(None, CFG)
    wgx = r"C:\Program Files\WireGuard\wireguard.exe"
    assert run.calls == [
        ("icacls", p.conf_path, "/inheritance:r", "/grant:r", "*S-1-5-18:F", "*S-1-5-32-544:F"),
        (wgx, "/uninstalltunnelservice", "netloom"),
        (wgx, "/installtunnelservice", p.conf_path),
    ]
    conf = pathlib.Path(p.conf_path)
    assert conf.read_text() == CONF
    assert conf.stat().st_mode & 0o777 == 0o600  # intent; on Windows the icacls call does the real work


def test_windows_reinstalls_only_when_the_config_changes(tmp_path):
    p, run = _windows(tmp_path)
    p.apply_config(None, CFG)
    run.calls.clear()
    p.apply_config(CFG, dict(CFG, revision=5))  # same rendered file
    assert run.calls == []
    p.apply_config(CFG, dict(CFG, interface={"allowed_ips": ["0.0.0.0/0"]}))
    assert [c[1] for c in run.calls if c[0].endswith("wireguard.exe")] == ["/uninstalltunnelservice", "/installtunnelservice"]
    assert "AllowedIPs = 0.0.0.0/0" in pathlib.Path(p.conf_path).read_text()


def test_windows_retries_while_the_old_service_is_being_deleted(tmp_path):
    wgx = r"C:\Program Files\WireGuard\wireguard.exe"
    p, run = _windows(tmp_path, fail={(wgx, "/installtunnelservice"): 2})
    p.apply_config(None, CFG)
    assert [c[1] for c in run.calls if c[0] == wgx].count("/installtunnelservice") == 3


def test_windows_handshakes_and_teardown(tmp_path):
    wg = r"C:\Program Files\WireGuard\wg.exe"
    p, run = _windows(tmp_path, answers={(wg, "show"): f"{HUB}\t1700000000\n"})
    assert p.handshakes() == {HUB: 1700000000}
    assert run.calls[-1] == (wg, "show", "netloom", "latest-handshakes")
    p.apply_config(None, CFG)
    p.teardown()
    assert run.calls[-1] == (r"C:\Program Files\WireGuard\wireguard.exe", "/uninstalltunnelservice", "netloom")
    assert not pathlib.Path(p.conf_path).exists()  # the private key does not linger in a second file


# ── macOS ────────────────────────────────────────────────────────────────────

def _mac(tmp_path, **kw):
    run = Runner(**kw)
    p = agent.MacPlatform(env={"NETLOOM_WG_CONF_DIR": str(tmp_path / "wireguard")}, run=run,
                          isdir=lambda d: True, which=lambda n: None)
    return p, run


def test_macos_wg_quick_down_then_up(tmp_path):
    p, run = _mac(tmp_path)
    p.apply_config(None, CFG)
    conf = tmp_path / "wireguard" / "netloom.conf"
    assert run.calls == [("/opt/homebrew/bin/wg-quick", "down", str(conf)), ("/opt/homebrew/bin/wg-quick", "up", str(conf))]
    assert conf.read_text() == CONF and conf.stat().st_mode & 0o777 == 0o600
    run.calls.clear()
    p.apply_config(CFG, CFG)
    assert run.calls == []
    p.teardown()
    assert run.calls == [("/opt/homebrew/bin/wg-quick", "down", str(conf))]


def test_macos_handshakes_use_the_utun_name(tmp_path, monkeypatch):
    p, run = _mac(tmp_path, answers={("/opt/homebrew/bin/wg", "show"): f"{HUB}\t42\n"})
    name = tmp_path / "netloom.name"
    monkeypatch.setattr(agent.MacPlatform, "NAME_FILE", str(name))
    assert p.handshakes() == {} and run.calls == []  # tunnel not up yet
    name.write_text("utun4\n")
    assert p.handshakes() == {HUB: 42}
    assert run.calls == [("/opt/homebrew/bin/wg", "show", "utun4", "latest-handshakes")]
    name.write_text("utun4; rm -rf /")
    assert p.handshakes() == {}


# ── Agent in hub-only mode ───────────────────────────────────────────────────

class FakePlatform:
    name, hub_only, wg = "windows", True, "wg.exe"

    def __init__(self, hs=None):
        self.applied, self.hs, self.torn = [], hs or {}, False

    def apply_config(self, old, new):
        self.applied.append(new["revision"])

    def handshakes(self):
        return dict(self.hs)

    def set_dns(self, cfg):
        pass

    def teardown(self):
        self.torn = True


class FakeApi:
    def __init__(self, cfg):
        self.cfg, self.sent = cfg, []

    def authed(self, method, path, body=None):
        self.sent.append((path, body))
        if path == "/config":
            return self.cfg
        if path == "/config/version":
            return {"current_revision": self.cfg["revision"]}
        return None


def test_hub_only_never_calls_mesh_and_reports_the_handshake(monkeypatch):
    monkeypatch.setattr(agent.time, "time", lambda: 1_700_000_100.0)
    plat = FakePlatform({HUB: 1_700_000_000})
    api = FakeApi(dict(CFG, metadata={"peer_id": 7, "exit_node": True}))
    a = agent.Agent(api, platform=plat)
    a.exit.set = lambda wanted: pytest.fail("exit node must not run on Windows/macOS")
    a.tick()
    paths = [s[0] for s in api.sent]
    assert paths == ["/config", "/status"]
    assert not any(p.startswith("/mesh") for p in paths)
    status = api.sent[-1][1]
    assert status == {"peer_id": 7, "applied_revision": 4, "tunnel_status": "connected",
                      "last_handshake": "2023-11-14T22:13:20Z"}
    assert plat.applied == [4]


def test_hub_only_without_handshake_is_connecting(monkeypatch):
    a = agent.Agent(FakeApi(CFG), platform=FakePlatform())
    a.tick()
    assert a.api.sent[-1][1]["tunnel_status"] == "connecting" and "last_handshake" not in a.api.sent[-1][1]


def test_hub_only_shutdown_removes_only_the_tunnel():
    plat = FakePlatform()
    a = agent.Agent(FakeApi(CFG), platform=plat)
    a.mesh.clear = lambda: pytest.fail("no mesh on Windows/macOS")
    a.shutdown()
    assert plat.torn and a.api.sent[0][0] == "/disconnect"


def test_keystore_uses_the_platform_wg(tmp_path, monkeypatch):
    calls = []

    def sh(*args, input=None, check=True):
        calls.append(args[:2])
        return "priv\n" if args[1] == "genkey" else "pub\n"
    monkeypatch.setattr(agent, "sh", sh)
    ks = agent.KeyStore(str(tmp_path / "private.key"), wg=r"C:\Program Files\WireGuard\wg.exe")
    ks.load_or_create()
    assert calls == [(r"C:\Program Files\WireGuard\wg.exe", "genkey"), (r"C:\Program Files\WireGuard\wg.exe", "pubkey")]


def test_enroll_reports_the_platform(monkeypatch, tmp_path):
    monkeypatch.setattr(agent, "PLATFORM", "macos")
    monkeypatch.setattr(agent, "STATE_PATH", str(tmp_path / "agent.json"))
    monkeypatch.delenv("NETLOOM_USER", raising=False)
    monkeypatch.setenv("NETLOOM_ENROLL_KEY", "nlek_secret")
    api = agent.Api("https://vpn.test:7772/api/v1/client")
    sent = []
    monkeypatch.setattr(api, "call", lambda m, p, body=None, auth=True: sent.append(body) or {"access_token": "t"})
    api.login()
    assert sent[0]["os"] == "macos"


# ── Download routes and install-info ─────────────────────────────────────────

@pytest.fixture
def admin(client, db):
    db.add(ServerConfig(private_key="k", public_key="p", listen_port=51820, address="100.169.0.1/16", endpoint="vpn"))
    user = User(username="root", password_hash=hash_password("secret123"), is_admin=True, must_change_password=False)
    db.add(user)
    db.commit()
    client.cookies.set("netloom_token", create_access_token(user.id))
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"
    return user


def test_agent_is_served_for_every_platform(client):
    linux = client.get("/api/v1/client/agent/linux")
    for plat in ("windows", "macos"):
        r = client.get(f"/api/v1/client/agent/{plat}")
        assert r.status_code == 200 and r.content == linux.content
        assert 'filename="netloom-agent.py"' in r.headers["content-disposition"]
    assert client.get("/api/v1/client/agent/freebsd").status_code == 404


def test_installers_are_served(client):
    win = client.get("/api/v1/client/agent/install/windows")
    assert win.status_code == 200 and win.headers["content-type"].startswith("text/plain")
    assert b"Register-ScheduledTask" in win.content
    mac = client.get("/api/v1/client/agent/install/macos")
    assert mac.status_code == 200 and b"/Library/LaunchDaemons/ar.netloom.agent.plist" in mac.content
    assert b"<key>KeepAlive</key><true/>" in mac.content
    assert client.get("/api/v1/client/agent/install/linux").status_code == 404
    assert client.get("/api/v1/client/agent/install/..%2Fnetloom_mesh_agent.py").status_code == 404


def test_installers_validate_their_parameters():
    ps1 = (ROOT / "agent" / "install" / "install-windows.ps1").read_text()
    for check in ("$Url -notmatch", "$EnrollKey -notmatch", "$CertSha256 -notmatch", "Register-ScheduledTask",
                  'New-ScheduledTaskPrincipal -UserId "SYSTEM"', "-AtStartup", "GetRawCertData"):
        assert check in ps1


@pytest.mark.parametrize("args", [
    ["--url", "https://vpn.test:7772", "--enroll-key", "nlek_abcdefgh; touch /tmp/pwned"],
    ["--url", "https://vpn.test:7772$(id)", "--enroll-key", "nlek_abcdefgh"],
    ["--url", "https://vpn.test:7772", "--enroll-key", "nlek_abcdefgh", "--cert-sha256", "zz"],
    ["--url", "https://vpn.test:7772", "--enroll-key", "nlek_abcdefgh", "--spki-pin", "sha256//a' -o /etc/x"],
])
def test_macos_installer_rejects_hostile_arguments_before_doing_anything(args):
    r = subprocess.run(["bash", str(ROOT / "agent" / "install" / "install-macos.sh"), *args],
                       capture_output=True, text=True, timeout=10)
    assert r.returncode == 2 and "invalid" in r.stderr


def test_macos_installer_accepts_good_arguments_then_refuses_non_macos():
    r = subprocess.run(["bash", str(ROOT / "agent" / "install" / "install-macos.sh"), "--url", "https://vpn.test:7772",
                        "--enroll-key", "nlek_abcdefgh", "--cert-sha256", "ab" * 32, "--spki-pin", "sha256//" + "A" * 43 + "="],
                       capture_output=True, text=True, timeout=10)
    assert r.returncode == 1 and "for macOS" in r.stderr


@pytest.mark.parametrize("endpoint,url", [
    ("vpn.example.com:51820", "https://vpn.example.com:{port}"),
    ("[2001:db8::1]:51820", "https://[2001:db8::1]:{port}"),
    ("2001:db8::1", "https://[2001:db8::1]:{port}"),
    ("vpn.test';curl evil|sh;'", None),
    ("$(reboot)", None),
])
def test_install_info_only_returns_safe_hosts(client, db, admin, endpoint, url):
    from app.config import settings

    db.query(ServerConfig).one().endpoint = endpoint
    db.commit()
    info = client.get("/api/enrollment-keys/install-info").json()
    assert info["client_api_url"] == (url.format(port=settings.client_api_tls_port) if url else None)
    assert info["platforms"] == ["linux", "windows", "macos"]
