"""SSH deploy/sync of branch routers, with an in-memory RouterOS / OPNsense stand-in."""
import base64
import json
import re

import pytest

from app.dependencies import require_admin, require_password_changed
from app.main import app
from app.models.network import Network
from app.models.peer import Peer
from app.models.router_target import RouterTarget
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services import sync_overview
from app.services.routers import service
from app.services.routers.desired import DesiredTunnel
from app.services.routers.mikrotik import MikroTikDriver, parse_terse
from app.services.routers.opnsense import OPNsenseDriver, build_script
from app.services.routers.ssh_transport import CommandResult, RouterError
from app.utils.secret_box import decrypt, encrypt

SITE_PRIV = "S" * 43 + "="
SITE_PUB = "P" * 43 + "="
HUB_PUB = "H" * 43 + "="


class FakeRouterOS:
    """Just enough RouterOS CLI for the commands the driver sends."""

    def __init__(self):
        self.host_key_fingerprint = "SHA256:fake"
        self.ifaces: list[dict] = []
        self.addresses: list[dict] = []
        self.peers: list[dict] = []
        self.routes: list[dict] = []
        self.lan_members: list[dict] = []
        self.log: list[str] = []

    @staticmethod
    def _terse(items):
        out = []
        for i, it in enumerate(items):
            pairs = " ".join(f'{k}="{v}"' if " " in str(v) or k.endswith("key") else f"{k}={v}"
                             for k, v in it.items() if not k.startswith("_"))
            out.append(f" {i}  {it.get('_flags', '')} {pairs}")
        return "\n".join(out) + "\n"

    @staticmethod
    def _args(text):
        return {k: v.strip('"') for k, v in re.findall(r'([a-z\-]+)=("[^"]*"|\S+)', text)}

    def run(self, command, stdin=None, timeout=60):
        self.log.append(command)
        ok = CommandResult(0, "", "")
        if command == "/system resource print":
            return CommandResult(0, "  version: 7.16.1 (stable)\n  board-name: hEX\n", "")
        m = re.fullmatch(r'/interface wireguard print terse where name="(.+)"', command)
        if m:
            return CommandResult(0, self._terse([i for i in self.ifaces if i["name"] == m[1]]), "")
        m = re.fullmatch(r'/ip address print terse where interface="(.+)"', command)
        if m:
            return CommandResult(0, self._terse([a for a in self.addresses if a["interface"] == m[1]]), "")
        m = re.fullmatch(r'/interface wireguard peers print terse where interface="(.+)"', command)
        if m:
            return CommandResult(0, self._terse([p for p in self.peers if p["interface"] == m[1]]), "")
        m = re.fullmatch(r'/ip route print terse where (gateway|comment)="(.+)"', command)
        if m:
            return CommandResult(0, self._terse([r for r in self.routes if r.get(m[1]) == m[2]]), "")
        if command == '/interface list print terse where name="LAN"':
            return CommandResult(0, ' 0  name=LAN\n', "")
        m = re.fullmatch(r'/interface list member print terse where list="LAN" interface="(.+)"', command)
        if m:
            return CommandResult(0, self._terse([x for x in self.lan_members if x["interface"] == m[1]]), "")
        if command.startswith("/interface wireguard add "):
            a = self._args(command[len("/interface wireguard add "):])
            self.ifaces.append({"name": a["name"], "public-key": SITE_PUB if a["private-key"] == SITE_PRIV else "OTHER",
                                "comment": a.get("comment", "")})
            return ok
        if command.startswith("/ip address add "):
            self.addresses.append(self._args(command[len("/ip address add "):]))
            return ok
        if command.startswith("/interface wireguard peers add "):
            self.peers.append(self._args(command[len("/interface wireguard peers add "):]))
            return ok
        m = re.fullmatch(r'/interface wireguard peers set \[find interface="(.+?)" public-key="(.+?)"\] (.+)', command)
        if m:
            for p in self.peers:
                if p["interface"] == m[1] and p["public-key"] == m[2]:
                    p.update(self._args(m[3]))
            return ok
        if command.startswith("/ip route add "):
            self.routes.append(self._args(command[len("/ip route add "):]))
            return ok
        m = re.fullmatch(r'/ip route remove \[find comment="(.+?)" dst-address=(\S+)\]', command)
        if m:
            self.routes = [r for r in self.routes if not (r.get("comment") == m[1] and r["dst-address"] == m[2])]
            return ok
        m = re.search(r'/interface list member add list=LAN interface="(.+?)"', command)
        if m:
            self.lan_members.append({"list": "LAN", "interface": m[1]})
            return ok
        return CommandResult(0, f"bad command name {command}", "")

    def close(self):
        pass


@pytest.fixture
def lab(db, monkeypatch):
    db.add(ServerConfig(private_key="s", public_key=HUB_PUB, listen_port=51820, address="100.169.0.1/16",
                        endpoint="vpn.example.test"))
    site = Peer(name="Sucursal Rosario", peer_type="branch_office", private_key=SITE_PRIV, public_key=SITE_PUB,
                assigned_ip="100.169.0.30/32")
    db.add(site)
    db.commit()
    db.add_all([Network(name="LAN Rosario", subnet="192.168.10.0/24", peer_id=site.id),
                Network(name="LAN Central", subnet="10.1.1.0/24")])
    target = RouterTarget(peer_id=site.id, vendor="mikrotik", host="192.168.10.1", port=22, username="admin",
                          auth_method="password", secret_encrypted=encrypt("pw"), interface_name="netloom")
    db.add(target)
    db.commit()
    fake = FakeRouterOS()
    monkeypatch.setattr(service, "transport_factory", lambda t, secret: fake)
    return {"site": site, "target": target, "fake": fake}


def test_parse_terse_handles_flags_and_quotes():
    items = parse_terse(' 0 X name=wg1 private-key="a b" comment=x\n 1    name=wg2\n')
    assert items[0]["name"] == "wg1" and items[0]["private-key"] == "a b" and items[0]["_flags"] == "X"
    assert items[1]["_flags"] == ""


def test_deploy_creates_tunnel_and_marks_revision_applied(db, lab):
    fake, target, site = lab["fake"], lab["target"], lab["site"]
    result = service.sync(db, target, create=True)
    assert result["ok"], result
    assert fake.ifaces[0]["name"] == "netloom"
    assert fake.addresses[0]["address"] == "100.169.0.30/32"
    assert set(fake.peers[0]["allowed-address"].split(",")) == {"10.1.1.0/24", "100.169.0.0/16"}
    assert sorted(r["dst-address"] for r in fake.routes) == ["10.1.1.0/24", "100.169.0.0/16"]
    assert all(r["comment"] == f"netloom-{site.id}" for r in fake.routes)
    assert fake.lan_members == [{"list": "LAN", "interface": "netloom"}]
    assert target.last_status == "in_sync" and target.applied_revision == site.config_revision
    assert site.applied_config_revision == site.config_revision
    # The private key never comes back in the response.
    assert SITE_PRIV not in json.dumps(result)
    # A second run changes nothing.
    fake.log.clear()
    again = service.sync(db, target, create=False)
    assert again["commands"] == [] and again["status"] == "in_sync"


def test_new_network_makes_router_outdated_and_sync_only_touches_routes(db, lab):
    fake, target, site = lab["fake"], lab["target"], lab["site"]
    service.sync(db, target, create=True)
    central = db.query(Network).filter(Network.name == "LAN Central").one()
    db.delete(central)
    db.add(Network(name="LAN Ventas", subnet="10.2.0.0/16"))
    db.commit()

    overview = sync_overview.build(db)
    row = next(i for i in overview["items"] if i["peer_id"] == site.id)
    assert row["channel"] == "router_ssh" and row["state"] == "outdated"

    check = service.check(db, target)
    assert check["status"] == "drift"
    assert check["missing_routes"] == ["10.2.0.0/16"] and check["extra_routes"] == ["10.1.1.0/24"]

    result = service.sync(db, target, create=False)
    assert result["ok"], result
    assert not any(c.startswith("/interface wireguard add") for c in result["commands"])
    assert sorted(r["dst-address"] for r in fake.routes) == ["10.2.0.0/16", "100.169.0.0/16"]
    assert set(fake.peers[0]["allowed-address"].split(",")) == {"10.2.0.0/16", "100.169.0.0/16"}
    row = next(i for i in sync_overview.build(db)["items"] if i["peer_id"] == site.id)
    assert row["state"] == "in_sync"


def test_sync_without_deploy_is_refused(db, lab):
    result = service.sync(db, lab["target"], create=False)
    assert not result["ok"] and result["status"] == "not_deployed"
    assert lab["fake"].ifaces == []


def test_existing_interface_with_other_key_is_not_touched(db, lab):
    lab["fake"].ifaces.append({"name": "netloom", "public-key": "OTHER"})
    result = service.sync(db, lab["target"], create=True)
    assert result["status"] == "conflict"
    assert lab["fake"].peers == [] and lab["fake"].routes == []


def test_manual_untagged_routes_are_respected(db, lab):
    fake, target = lab["fake"], lab["target"]
    service.sync(db, target, create=True)
    fake.routes = [r for r in fake.routes if r["dst-address"] != "10.1.1.0/24"]
    fake.routes.append({"dst-address": "10.1.1.0/24", "gateway": "netloom"})  # created by hand, no comment
    result = service.check(db, target)
    assert result["in_sync"] and any("sin etiqueta" in n for n in result["notes"])


def test_auto_sync_only_runs_for_deployed_auto_routers(db, lab):
    fake, target = lab["fake"], lab["target"]
    assert service.sync_outdated(db, only_auto=True) == []  # not enabled
    target.auto_sync = True
    db.commit()
    assert service.sync_outdated(db, only_auto=True) == []  # never deployed: explicit action only
    service.sync(db, target, create=True)
    db.add(Network(name="LAN Nueva", subnet="172.16.5.0/24"))
    db.commit()
    results = service.sync_outdated(db, only_auto=True)
    assert [r["ok"] for r in results] == [True]
    assert "172.16.5.0/24" in [r["dst-address"] for r in fake.routes]


def test_host_key_pinned_on_first_use(db, lab):
    assert lab["target"].host_key_fingerprint is None
    assert service.test_connection(db, lab["target"])["ok"]
    assert lab["target"].host_key_fingerprint == "SHA256:fake"


def test_full_tunnel_site_never_gets_default_route(db, lab):
    lab["site"].tunnel_mode = "full"
    db.commit()
    result = service.sync(db, lab["target"], create=True)
    assert result["ok"] and result["warnings"]
    assert "0.0.0.0/0" not in [r["dst-address"] for r in lab["fake"].routes]


def test_secret_box_roundtrip():
    token = encrypt("s3cret")
    assert token != "s3cret" and decrypt(token) == "s3cret"


# -- OPNsense -----------------------------------------------------------------

def _desired(**kw):
    base = dict(peer_id=7, peer_name="Planta", interface="netloom", private_key=SITE_PRIV, public_key=SITE_PUB,
                address="100.169.0.40/32", server_public_key=HUB_PUB, preshared_key=None,
                endpoint_host="vpn.example.test", endpoint_port=51820, keepalive=25,
                allowed_ips=["10.1.1.0/24", "100.169.0.0/16"], revision=3)
    base.update(kw)
    return DesiredTunnel(**base).validate()


def test_opnsense_script_carries_payload_as_data_only():
    d = _desired()
    script = build_script(d, "apply", create=True)
    encoded = re.search(r"base64_decode\('([^']+)'\)", script)[1]
    payload = json.loads(base64.b64decode(encoded))
    assert payload["allowed"] == ["10.1.1.0/24", "100.169.0.0/16"] and payload["create"] is True
    assert SITE_PRIV not in script.replace(encoded, "")


class FakeOPNsense:
    host_key_fingerprint = "SHA256:opn"

    def __init__(self, state):
        self.state = state
        self.calls = []

    def run(self, command, stdin=None, timeout=60):
        self.calls.append(command)
        if command == "opnsense-version":
            return CommandResult(0, "OPNsense 24.7.9\n", "")
        if command.endswith("php"):
            payload = json.loads(base64.b64decode(re.search(r"base64_decode\('([^']+)'\)", stdin)[1]))
            if payload["action"] == "apply":
                self.state = {"enabled": "1",
                              "instance": {"uuid": "i1", "enabled": "1", "pubkey": payload["instance_pubkey"],
                                           "peers": "c1", "disableroutes": "0"},
                              "peer": {"uuid": "c1", "enabled": "1", "pubkey": payload["server_pubkey"],
                                       "tunneladdress": ",".join(payload["allowed"]),
                                       "serveraddress": payload["endpoint"], "serverport": str(payload["endpoint_port"])}}
            return CommandResult(0, "noise\nNETLOOM_JSON:" + json.dumps({"state": self.state}) + "\n", "")
        if command.startswith("configctl"):
            return CommandResult(0, "OK\n", "")
        raise AssertionError(command)

    def close(self):
        pass


def test_opnsense_inspect_and_apply():
    fake = FakeOPNsense({"enabled": "0", "instance": None, "peer": None})
    driver = OPNsenseDriver(fake)
    d = _desired()
    assert driver.identify().startswith("OPNsense")
    assert not driver.inspect(d).deployed
    with pytest.raises(RouterError) as exc:
        driver.apply(d, create=False)
    assert exc.value.status == "not_deployed"
    _, inspection = driver.apply(d, create=True)
    assert inspection.in_sync, inspection.differences
    assert "configctl wireguard configure" in fake.calls
    d2 = _desired(allowed_ips=["10.9.0.0/16", "100.169.0.0/16"])
    drift = driver.inspect(d2)
    assert drift.missing_routes == ["10.9.0.0/16"] and drift.extra_routes == ["10.1.1.0/24"]


# -- API ----------------------------------------------------------------------

@pytest.fixture
def admin_client(client, db):
    admin = User(username="root", password_hash="x", is_admin=True)
    db.add(admin)
    db.commit()
    app.dependency_overrides[require_admin] = lambda: admin
    app.dependency_overrides[require_password_changed] = lambda: admin
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"
    yield client


def test_api_create_never_returns_secret_and_overview(admin_client, db, lab):
    db.delete(lab["target"])
    db.commit()
    body = {"peer_id": lab["site"].id, "vendor": "mikrotik", "host": "10.0.0.1", "username": "admin",
            "secret": "hunter2", "interface_name": "netloom"}
    res = admin_client.post("/api/routers", json=body)
    assert res.status_code == 201, res.text
    assert "hunter2" not in res.text and res.json()["has_secret"] is True
    assert admin_client.post("/api/routers", json=body).status_code == 409
    bad = admin_client.post("/api/routers", json={**body, "interface_name": 'x"; /system reset'})
    assert bad.status_code == 422
    router_id = res.json()["id"]
    deploy = admin_client.post(f"/api/routers/{router_id}/deploy")
    assert deploy.json()["ok"], deploy.text
    overview = admin_client.get("/api/sync/overview").json()
    assert overview["counts"] == {"in_sync": 1}
    assert admin_client.post("/api/sync/routers").json()["total"] == 0
