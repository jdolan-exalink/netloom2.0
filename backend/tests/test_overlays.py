"""Multi-network (F12): extra WireGuard overlays next to the default wg0."""
import hashlib

import pytest
from alembic import command
from sqlalchemy import inspect, text

from app.models.network import Network
from app.models.overlay import Overlay
from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services import dns_service, iptables_service, mesh_service, overlay_service, sync_service, wg_service
from app.services.auth_service import create_access_token, hash_password
from app.services.config_service import generate_client_config, generate_full_server_config, build_server_allowed_ips
from app.services.policy_compiler import compile_client_allowed_ips
from app.services.wg_service import PeerStatus
from tests.test_migrations import fresh_db  # noqa: F401  (fixture)


def _user(db, name, role="admin"):
    u = User(username=name, password_hash=hash_password("secret123"), is_admin=True, must_change_password=False, role=role)
    db.add(u)
    db.commit()
    return u


def _as(client, user):
    client.cookies.set("netloom_token", create_access_token(user.id))
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"


@pytest.fixture
def hub(db, monkeypatch):
    applied = []
    monkeypatch.setattr(wg_service, "apply_config", lambda db: applied.append(True))
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: {})
    monkeypatch.setattr(overlay_service, "interface_up", lambda iface: False)
    cfg = ServerConfig(private_key="srv-priv", public_key="srv-pub", listen_port=51820, address="100.169.0.1/16",
                       endpoint="vpn.example.com", dns="1.1.1.1")
    db.add(cfg)
    db.commit()
    return dict(cfg=cfg, applied=applied)


@pytest.fixture
def admin(client, db, hub):
    user = _user(db, "root")
    _as(client, user)
    return user


def _create(client, **body):
    body = {"name": "Clientes", "subnet": "10.60.0.0/24", **body}
    return client.post("/api/overlays", json=body)


# ── CRUD ──────────────────────────────────────────────────────────────────────

def test_create_list_get_update_overlay(client, db, admin, hub):
    r = _create(client, description="red de clientes")
    assert r.status_code == 201, r.text
    ov = r.json()
    assert ov["interface_name"] == "wg1"
    assert ov["listen_port"] == 51821
    assert ov["address"] == "10.60.0.1/24"
    assert ov["subnet"] == "10.60.0.0/24"
    assert ov["isolated"] is True and ov["enabled"] is True
    assert ov["effective_endpoint"] == "vpn.example.com"
    assert ov["public_key"] and "private_key" not in ov
    assert hub["applied"]

    second = _create(client, name="Lab", subnet="10.61.0.0/24").json()
    assert (second["interface_name"], second["listen_port"]) == ("wg2", 51822)

    listing = client.get("/api/overlays").json()
    assert listing["default"]["interface_name"] == "wg0"
    assert listing["default"]["subnet"] == "100.169.0.0/16"
    assert [o["name"] for o in listing["overlays"]] == ["Clientes", "Lab"]
    assert listing["suggested_interface"] == "wg3" and listing["suggested_port"] == 51823

    assert client.get(f"/api/overlays/{ov['id']}").json()["name"] == "Clientes"
    r = client.patch(f"/api/overlays/{ov['id']}", json={"name": "Clientes VIP", "endpoint": "vpn2.example.com",
                                                       "listen_port": 51900, "isolated": False})
    assert r.status_code == 200, r.text
    assert r.json()["effective_endpoint"] == "vpn2.example.com"
    assert r.json()["listen_port"] == 51900 and r.json()["isolated"] is False

    assert client.post(f"/api/overlays/{ov['id']}/disable").json()["enabled"] is False
    assert client.post(f"/api/overlays/{ov['id']}/enable").json()["enabled"] is True

    from app.models.audit import AuditLog
    actions = {a.action for a in db.query(AuditLog).all()}
    assert {"overlay.create", "overlay.update", "overlay.disable", "overlay.enable"} <= actions


def test_explicit_interface_and_port(client, admin):
    r = _create(client, interface_name="wg7", listen_port=51999)
    assert r.status_code == 201, r.text
    assert (r.json()["interface_name"], r.json()["listen_port"]) == ("wg7", 51999)


@pytest.mark.parametrize("body,code", [
    ({"subnet": "100.169.5.0/24"}, 409),          # inside the default subnet
    ({"subnet": "192.168.50.0/24"}, 409),         # a LAN
    ({"subnet": "nonsense"}, 422),
    ({"subnet": "10.0.0.0/8"}, 422),              # too big
    ({"interface_name": "wg0"}, 422),
    ({"interface_name": "eth0"}, 422),
    ({"interface_name": "wg1; rm -rf /"}, 422),
    ({"listen_port": 51820}, 409),                # the default overlay's port
    ({"endpoint": "evil host\nPostUp=x"}, 422),
])
def test_validation(client, db, admin, body, code):
    db.add(Network(name="Oficina", subnet="192.168.50.0/24"))
    db.commit()
    r = _create(client, **{"subnet": "10.60.0.0/24", **body})
    assert r.status_code == code, r.text
    assert db.query(Overlay).count() == 0


def test_clashes_with_other_overlays(client, admin):
    assert _create(client).status_code == 201
    assert _create(client, name="Otra", subnet="10.60.0.128/25").status_code == 409  # overlapping subnet
    assert _create(client, name="Otra", subnet="10.62.0.0/24", listen_port=51821).status_code == 409  # port
    assert _create(client, name="Otra", subnet="10.62.0.0/24", interface_name="wg1").status_code == 409
    assert _create(client, subnet="10.63.0.0/24").status_code == 409  # duplicate name


def test_lans_cannot_take_an_overlay_subnet(client, admin):
    assert _create(client).status_code == 201
    r = client.post("/api/networks", json={"name": "Choque", "subnet": "10.60.0.0/25"})
    assert r.status_code == 409


# ── peers in an overlay ───────────────────────────────────────────────────────

def _roadwarrior(client, **body):
    r = client.post("/api/peers/roadwarrior", json={"name": "laptop", **body})
    assert r.status_code == 201, r.text
    return r.json()


def test_peer_gets_ip_in_overlay_subnet_and_overlay_config(client, db, admin, hub):
    ov = _create(client, endpoint="clientes.example.com").json()
    legacy = _roadwarrior(client, name="wg0-laptop")
    assert legacy["assigned_ip"].startswith("100.169.") and legacy["overlay_id"] is None
    p1 = _roadwarrior(client, name="cli-1", overlay_id=ov["id"])
    p2 = _roadwarrior(client, name="cli-2", overlay_id=ov["id"])
    assert (p1["assigned_ip"], p2["assigned_ip"]) == ("10.60.0.2/32", "10.60.0.3/32")
    assert p1["overlay_id"] == ov["id"] and p1["overlay_name"] == "Clientes"

    conf = client.get(f"/api/peers/{p1['id']}/config").text
    overlay = db.get(Overlay, ov["id"])
    assert f"PublicKey = {overlay.public_key}" in conf
    assert "Endpoint = clientes.example.com:51821" in conf
    assert "AllowedIPs = 10.60.0.0/24" in conf
    assert "100.169.0.0/16" not in conf and "srv-pub" not in conf
    assert "DNS = 1.1.1.1" in conf  # overlay has no DNS: falls back to the server's

    legacy_conf = client.get(f"/api/peers/{legacy['id']}/config").text
    assert "PublicKey = srv-pub" in legacy_conf and "Endpoint = vpn.example.com:51820" in legacy_conf

    # The hub configs: wg0 never lists overlay peers, the overlay lists only its own.
    wg1 = overlay_service.server_config_text(db, overlay)
    assert f"PrivateKey = {overlay.private_key}" in wg1 and "ListenPort = 51821" in wg1
    assert "Address = 10.60.0.1/24" in wg1 and "PostUp" not in wg1
    assert "cli-1" in wg1 and "cli-2" in wg1 and "wg0-laptop" not in wg1


def test_unknown_overlay_is_rejected(client, admin):
    r = client.post("/api/peers/roadwarrior", json={"name": "x", "overlay_id": 999})
    assert r.status_code == 400


def test_default_overlay_configs_and_digests_unchanged(client, db, admin, hub):
    """Creating overlays (and peers in them) must not touch any wg0 peer."""
    legacy = db.get(Peer, _roadwarrior(client, name="prod")["id"])
    cfg = hub["cfg"]

    def snapshot():
        db.refresh(legacy)
        conf = generate_client_config(legacy, cfg, compile_client_allowed_ips(db, legacy.id))
        sync_service.refresh_revisions(db)
        db.refresh(legacy)
        return conf, legacy.desired_config_hash, legacy.config_revision

    before = snapshot()
    ov = _create(client).json()
    _roadwarrior(client, name="cli", overlay_id=ov["id"])
    client.patch(f"/api/overlays/{ov['id']}", json={"listen_port": 51950, "dns": "9.9.9.9"})
    assert snapshot() == before

    # The digest is the same function of the config as before multi-network existed.
    conf, digest, _ = before
    assert digest == hashlib.sha256((conf + "True").encode()).hexdigest()


def test_overlay_change_bumps_only_its_peers(client, db, admin):
    ov = _create(client).json()
    legacy = db.get(Peer, _roadwarrior(client, name="prod")["id"])
    member = db.get(Peer, _roadwarrior(client, name="cli", overlay_id=ov["id"])["id"])
    sync_service.refresh_revisions(db)
    rev_legacy, rev_member = legacy.config_revision, member.config_revision
    client.patch(f"/api/overlays/{ov['id']}", json={"listen_port": 51950})
    sync_service.refresh_revisions(db)
    db.refresh(legacy)
    db.refresh(member)
    assert legacy.config_revision == rev_legacy
    assert member.config_revision > rev_member


def test_wg0_server_config_excludes_overlay_peers(client, db, admin, tmp_path, monkeypatch):
    ov = _create(client).json()
    _roadwarrior(client, name="prod")
    _roadwarrior(client, name="cli", overlay_id=ov["id"])
    cfg = db.query(ServerConfig).first()
    peers = db.query(Peer).filter(Peer.overlay_id.is_(None)).all()
    expected = generate_full_server_config(cfg, [(p, build_server_allowed_ips(p)) for p in peers])

    from app.config import settings
    import app.services.wg_service as real_wg
    monkeypatch.setattr(settings, "wg_config_path", str(tmp_path))
    calls = []

    class Done:
        returncode = 0
        stderr = stdout = ""

    def run(cmd, input_data=None):
        calls.append(cmd)
        return Done()
    monkeypatch.setattr(real_wg, "_run", run)
    monkeypatch.setattr(overlay_service, "_run", lambda cmd, input_data=None: (calls.append(cmd), Done())[1])
    monkeypatch.setattr(real_wg, "reconcile_routes", lambda db: None)
    monkeypatch.setattr(real_wg.iptables_service, "apply_iptables_rules", lambda db: None)
    from app.services import exit_service
    monkeypatch.setattr(exit_service, "apply", lambda db: None)
    real_wg._apply_config(db)

    assert (tmp_path / "wg0.conf").read_text() == expected
    wg1 = (tmp_path / "wg1.conf").read_text()
    assert "# cli" in wg1 and "# prod" not in wg1
    assert ["wg", "syncconf", "wg1", "/dev/stdin"] in calls
    assert ["wg-quick", "up", "wg1"] in calls  # interface_up is mocked False


def test_disabled_overlay_is_brought_down(db, hub, tmp_path, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "wg_config_path", str(tmp_path))
    ov = Overlay(name="x", interface_name="wg3", subnet="10.70.0.0/24", address="10.70.0.1/24", listen_port=51830,
                 private_key="p", public_key="q", enabled=False)
    db.add(ov)
    db.commit()
    calls = []

    class Done:
        returncode = 0
        stderr = ""
    monkeypatch.setattr(overlay_service, "interface_up", lambda iface: True)
    monkeypatch.setattr(overlay_service, "_run", lambda cmd, input_data=None: (calls.append(cmd), Done())[1])
    assert overlay_service.apply_all(db) == []
    assert calls == [["wg-quick", "down", "wg3"]]
    assert (tmp_path / "wg3.conf").exists()


def test_failing_overlay_does_not_raise(db, hub, tmp_path, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "wg_config_path", str(tmp_path))
    db.add(Overlay(name="x", interface_name="wg3", subnet="10.70.0.0/24", address="10.70.0.1/24", listen_port=51830,
                   private_key="p", public_key="q"))
    db.commit()

    def boom(cmd, input_data=None):
        raise FileNotFoundError("wg-quick")
    monkeypatch.setattr(overlay_service, "_run", boom)
    errors = overlay_service.apply_all(db)
    assert len(errors) == 1 and errors[0].startswith("wg3")


def test_move_peer_between_overlays_re_addresses_it(client, db, admin):
    ov = _create(client).json()
    p = _roadwarrior(client, name="mover")
    r = client.patch(f"/api/peers/{p['id']}", json={"overlay_id": ov["id"]})
    assert r.status_code == 200, r.text
    assert r.json()["assigned_ip"] == "10.60.0.2/32" and r.json()["overlay_name"] == "Clientes"
    r = client.patch(f"/api/peers/{p['id']}", json={"overlay_id": None})
    assert r.status_code == 200
    assert r.json()["assigned_ip"].startswith("100.169.") and r.json()["overlay_id"] is None


# ── isolation, mesh, DNS, exit ────────────────────────────────────────────────

def test_client_routes_respect_isolation(client, db, admin):
    db.add(Network(name="Hub LAN", subnet="192.168.10.0/24"))
    db.commit()
    ov = _create(client).json()
    site = client.post("/api/peers/branch-office", json={"name": "sucursal", "remote_subnets": ["192.168.20.0/24"]})
    assert site.status_code == 201, site.text
    member = _roadwarrior(client, name="cli", overlay_id=ov["id"])
    legacy = _roadwarrior(client, name="prod")

    routes = compile_client_allowed_ips(db, member["id"])
    assert "10.60.0.0/24" in routes and "192.168.10.0/24" in routes
    assert "192.168.20.0/24" not in routes and "100.169.0.0/16" not in routes
    assert "10.60.0.0/24" not in compile_client_allowed_ips(db, legacy["id"])

    client.patch(f"/api/overlays/{ov['id']}", json={"isolated": False})
    routes = compile_client_allowed_ips(db, member["id"])
    assert "192.168.20.0/24" in routes and "100.169.0.0/16" in routes
    assert "10.60.0.0/24" in compile_client_allowed_ips(db, legacy["id"])


def test_firewall_isolates_overlays(client, db, admin):
    no_overlays, _ = iptables_service.build_rules(db, "eth0", "192.0.2.1")
    assert "wg1" not in no_overlays
    ov = _create(client).json()
    _create(client, name="Lab", subnet="10.61.0.0/24", isolated=False)
    _roadwarrior(client, name="cli", overlay_id=ov["id"])
    payload, _ = iptables_service.build_rules(db, "eth0", "192.0.2.1")
    lines = payload.splitlines()
    drops = [line for line in lines if line.endswith("-j DROP") and " -o " in line]
    assert "-A NETLOOM-FWD -i wg1 -o wg0 -j DROP" in drops
    assert "-A NETLOOM-FWD -i wg0 -o wg1 -j DROP" in drops
    assert "-A NETLOOM-FWD -i wg1 -o wg2 -j DROP" in drops  # overlays never talk to each other
    assert "-A NETLOOM-FWD -i wg2 -o wg0 -j DROP" not in drops  # Lab is not isolated
    # Isolation comes before every ACCEPT (also established sessions).
    first_accept = next(i for i, line in enumerate(lines) if "ACCEPT" in line)
    assert all(lines.index(d) < first_accept for d in drops)
    assert "-A NETLOOM-FWD -i wg1 -j ACCEPT" in lines and "-A NETLOOM-FWD -i wg0 -j ACCEPT" in lines
    assert "-A NETLOOM-POST -s 10.60.0.2/32 -o eth0 -j MASQUERADE" in lines


def test_firewall_on_per_peer_rules_use_the_overlay_interface(client, db, admin, hub):
    hub["cfg"].firewall_enabled = True
    db.commit()
    ov = _create(client).json()
    _roadwarrior(client, name="cli", overlay_id=ov["id"])
    payload, _ = iptables_service.build_rules(db, "eth0", "192.0.2.1")
    assert "-A NETLOOM-FWD -i wg1 -s 10.60.0.2/32 -j DROP" in payload
    assert "-i wg0 -s 10.60.0.2/32" not in payload


def test_mesh_only_within_one_overlay(db, hub):
    from datetime import datetime, timezone
    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    hub["cfg"].mesh_enabled = True
    ov = Overlay(name="x", interface_name="wg1", subnet="10.60.0.0/24", address="10.60.0.1/24", listen_port=51821,
                 private_key="p", public_key="q")
    db.add(ov)
    db.commit()
    peers = {}
    for name, ip, overlay_id in (("a", "100.169.0.2/32", None), ("b", "100.169.0.3/32", None),
                                 ("c", "10.60.0.2/32", ov.id), ("d", "10.60.0.3/32", ov.id)):
        p = Peer(name=name, peer_type="roadwarrior", private_key="k", public_key=f"k{name}", assigned_ip=ip,
                 overlay_id=overlay_id)
        db.add(p)
        db.commit()
        mesh_service.report_candidates(db, p, listen_port=51900, local_endpoints=["192.168.1.9:51900"], now=now)
        peers[name] = p
    statuses: dict[str, PeerStatus] = {}
    assert [m.name for m in mesh_service.peers_for(db, peers["a"], statuses, now=now)] == ["b"]
    assert [m.name for m in mesh_service.peers_for(db, peers["c"], statuses, now=now)] == ["d"]


def test_hub_dns_and_exit_stay_on_the_default_overlay(client, db, admin, hub):
    ov = _create(client).json()
    member = _roadwarrior(client, name="cli", overlay_id=ov["id"])
    _roadwarrior(client, name="prod")
    zone = dns_service.build_zone(db)
    assert any(name.startswith("prod.") for name in zone.names)
    assert not any(name.startswith("cli.") for name in zone.names)

    hub["cfg"].dns_enabled = True
    db.commit()
    conf = client.get(f"/api/peers/{member['id']}/config").text
    assert "DNS = 10.60.0.1, netloom" in conf  # the hub resolver on the overlay's own address, never wg0's
    assert "100.169.0.1" not in conf

    assert client.put("/api/gateways/exit", json={"peer_id": member["id"]}).status_code == 409
    candidates = client.get("/api/gateways").json()["exit_candidates"]
    assert member["id"] not in [c["peer_id"] for c in candidates]


def test_metrics_and_dashboard_count_peers_per_overlay(client, db, admin, monkeypatch):
    from app.services import dashboard_service
    monkeypatch.setattr(dashboard_service, "get_peer_statuses", lambda *a, **k: {})
    assert client.get("/api/dashboard/stats").json()["overlays"] == []
    ov = _create(client).json()
    _roadwarrior(client, name="cli", overlay_id=ov["id"])
    _roadwarrior(client, name="prod")
    stats = client.get("/api/dashboard/stats").json()["overlays"]
    assert [(o["name"], o["peers"]) for o in stats] == [("default", 1), ("Clientes", 1)]
    from app.routers.metrics import render
    text_out = render(db)
    assert 'netloom_overlay_peers{overlay="Clientes"} 1' in text_out
    assert 'netloom_overlay_peers{overlay="default"} 1' in text_out


# ── delete and roles ──────────────────────────────────────────────────────────

def test_delete_refused_while_peers_attached(client, db, admin, monkeypatch):
    removed = []
    monkeypatch.setattr(overlay_service, "remove_interface", removed.append)
    ov = _create(client).json()
    p = _roadwarrior(client, name="cli", overlay_id=ov["id"])
    assert client.delete(f"/api/overlays/{ov['id']}").status_code == 409
    assert db.query(Overlay).count() == 1
    assert client.delete(f"/api/peers/{p['id']}").status_code in (200, 204)
    assert client.delete(f"/api/overlays/{ov['id']}").status_code == 204
    assert db.query(Overlay).count() == 0 and removed == ["wg1"]
    assert client.get(f"/api/overlays/{ov['id']}").status_code == 404


@pytest.mark.parametrize("role", ["operator", "viewer"])
def test_only_admins_change_overlays(client, db, hub, role):
    root = _user(db, "root")
    _as(client, root)
    ov = _create(client).json()
    _as(client, _user(db, "someone", role=role))
    assert client.get("/api/overlays").status_code == 200
    assert _create(client, name="Nope", subnet="10.80.0.0/24").status_code == 403
    assert client.patch(f"/api/overlays/{ov['id']}", json={"name": "x"}).status_code == 403
    assert client.post(f"/api/overlays/{ov['id']}/disable").status_code == 403
    assert client.delete(f"/api/overlays/{ov['id']}").status_code == 403


def test_rbac_policy_keeps_overlays_admin_only():
    from app.services import rbac
    assert rbac.allowed("operator", "POST", "/api/overlays") is False
    assert rbac.allowed("operator", "DELETE", "/api/overlays/1") is False
    assert rbac.allowed("admin", "POST", "/api/overlays") is True


# ── migration ─────────────────────────────────────────────────────────────────

def test_migration_adds_overlays_and_keeps_existing_peers(fresh_db):  # noqa: F811
    url, cfg, connect = fresh_db
    command.upgrade(cfg, "4b7e2c9d1a05")
    eng = connect()
    with eng.begin() as conn:
        conn.execute(text(
            "INSERT INTO peers (name, peer_type, private_key, public_key, assigned_ip, tunnel_mode, "
            "persistent_keepalive, config_revision, is_enabled, is_system, key_source, disabled_with_owner, "
            "mesh_nat, mesh_firewall) VALUES ('prod', 'roadwarrior', 'k', 'pub', '100.169.0.2/32', 'split', 25, 3, "
            "true, false, 'server', false, 'unknown', false)"
        ))
    command.upgrade(cfg, "head")
    insp = inspect(connect())
    assert "overlays" in insp.get_table_names()
    assert "overlay_id" in {c["name"] for c in insp.get_columns("peers")}
    with connect().connect() as conn:
        row = conn.execute(text("SELECT name, assigned_ip, overlay_id, config_revision FROM peers")).one()
    assert tuple(row) == ("prod", "100.169.0.2/32", None, 3)
    command.downgrade(cfg, "4b7e2c9d1a05")
    assert "overlays" not in inspect(connect()).get_table_names()
