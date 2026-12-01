"""GET /api/connection-logs/stats used to 500: the service never returned
online_peers / offline_peers, which ConnectionStats requires."""
from types import SimpleNamespace

from app.models.peer import Peer
from app.schemas.connection_log import ConnectionStats
from app.services import connection_log_service, wg_service


def _peer(name, key, enabled=True, peer_type="roadwarrior", ip="100.169.0.10/32"):
    return Peer(name=name, peer_type=peer_type, private_key="k", public_key=key, assigned_ip=ip, is_enabled=enabled)


def test_stats_validate_on_empty_database(db, monkeypatch):
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda: {})
    stats = ConnectionStats.model_validate(connection_log_service.get_stats(db))
    assert stats.total_events == 0
    assert stats.online_peers == 0
    assert stats.offline_peers == 0


def test_stats_count_online_and_offline_enabled_peers(db, monkeypatch):
    db.add_all([
        _peer("a", "ka", ip="100.169.0.11/32"),
        _peer("b", "kb", ip="100.169.0.12/32"),
        _peer("c", "kc", enabled=False, ip="100.169.0.13/32"),
        _peer("srv", "ks", peer_type="server", ip="100.169.0.1/32"),
    ])
    db.commit()
    monkeypatch.setattr(
        wg_service,
        "get_peer_statuses",
        lambda: {"ka": SimpleNamespace(is_online=True), "kc": SimpleNamespace(is_online=True), "ks": SimpleNamespace(is_online=True)},
    )
    stats = ConnectionStats.model_validate(connection_log_service.get_stats(db))
    assert stats.online_peers == 1
    assert stats.offline_peers == 1
