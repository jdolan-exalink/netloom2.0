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
