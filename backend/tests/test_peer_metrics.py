"""Per-device metrics: traffic and connection history sampled from the hub's WireGuard counters."""
from datetime import datetime, timedelta

import pytest

from app.models.peer import Peer
from app.models.peer_metric import PeerMetricHourly, PeerMetricSample
from app.services import peer_metrics_service as pm
from app.services.wg_service import PeerStatus

T0 = datetime(2026, 12, 16, 10, 0, 0)


def _st(key, rx, tx, online=True):
    return PeerStatus(public_key=key, endpoint=None, last_handshake=1 if online else 0,
                      rx_bytes=rx, tx_bytes=tx, is_online=online)


@pytest.fixture
def peers(db):
    a = Peer(name="a", peer_type="roadwarrior", private_key="p", public_key="ka", assigned_ip="10.8.0.2/32",
             org_id=1, created_at=T0 - timedelta(days=60))
    b = Peer(name="b", peer_type="roadwarrior", private_key="p", public_key="kb", assigned_ip="10.8.0.3/32",
             org_id=1, created_at=T0 - timedelta(days=60))
    srv = Peer(name="srv", peer_type="server", private_key="p", public_key="ks", assigned_ip="10.8.0.1/32",
               org_id=1, is_system=True)
    db.add_all([a, b, srv])
    db.commit()
    return a, b, srv


def _rows(db, peer_id=None):
    q = db.query(PeerMetricSample).order_by(PeerMetricSample.ts, PeerMetricSample.peer_id)
    if peer_id is not None:
        q = q.filter(PeerMetricSample.peer_id == peer_id)
    return [(r.rx_bytes, r.tx_bytes, r.connected) for r in q.all()]


# ── Sampler ──────────────────────────────────────────────────────────────────

def test_first_sample_is_a_baseline_then_deltas(db, peers):
    a, _, _ = peers
    s = pm.Sampler()
    s.sample(db, {"ka": _st("ka", 1000, 500)}, T0)
    s.sample(db, {"ka": _st("ka", 1600, 900)}, T0 + timedelta(seconds=60))
    assert _rows(db, a.id) == [(0, 0, True), (600, 400, True)]


def test_counter_reset_counts_zero_and_starts_over(db, peers):
    a, _, _ = peers
    s = pm.Sampler()
    s.sample(db, {"ka": _st("ka", 5000, 5000)}, T0)
    s.sample(db, {"ka": _st("ka", 100, 9000)}, T0 + timedelta(seconds=60))  # WireGuard restarted (rx went back)
    s.sample(db, {"ka": _st("ka", 300, 9100)}, T0 + timedelta(seconds=120))
    assert _rows(db, a.id) == [(0, 0, True), (0, 0, True), (200, 100, True)]


def test_key_change_starts_over(db, peers):
    a, _, _ = peers
    s = pm.Sampler()
    s.sample(db, {"ka": _st("ka", 100, 100)}, T0)
    a.public_key = "ka2"
    db.commit()
    s.sample(db, {"ka2": _st("ka2", 5000, 7000)}, T0 + timedelta(seconds=60))
    s.sample(db, {"ka2": _st("ka2", 5100, 7300)}, T0 + timedelta(seconds=120))
    assert _rows(db, a.id) == [(0, 0, True), (0, 0, True), (100, 300, True)]


def test_idle_offline_devices_write_nothing(db, peers):
    a, b, _ = peers
    s = pm.Sampler()
    st = {"ka": _st("ka", 10, 10, online=False), "kb": _st("kb", 10, 10), "ks": _st("ks", 1, 1)}
    assert s.sample(db, st, T0) == 1  # b connected; a offline and idle; the server is not a device
    st = {"ka": _st("ka", 50, 10, online=False), "kb": _st("kb", 10, 10)}
    s.sample(db, st, T0 + timedelta(seconds=60))
    assert _rows(db, a.id) == [(40, 0, False)]  # traffic is kept even without a recent handshake
    assert _rows(db, b.id) == [(0, 0, True), (0, 0, True)]


def test_reset_forgets_baselines(db, peers):
    a, _, _ = peers
    s = pm.Sampler()
    s.sample(db, {"ka": _st("ka", 100, 100)}, T0)
    s.reset()  # leadership lost: another hub has other counters
    s.sample(db, {"ka": _st("ka", 900, 900)}, T0 + timedelta(seconds=60))
    assert _rows(db, a.id) == [(0, 0, True), (0, 0, True)]


# ── Hourly rollups and retention ─────────────────────────────────────────────

def _sample(db, peer, ts, rx=0, tx=0, connected=True):
    db.add(PeerMetricSample(peer_id=peer.id, ts=ts, rx_bytes=rx, tx_bytes=tx, connected=connected))


def _hourly(db):
    return [(h.peer_id, h.hour, h.rx_bytes, h.tx_bytes, h.connected_samples, h.samples)
            for h in db.query(PeerMetricHourly).order_by(PeerMetricHourly.hour, PeerMetricHourly.peer_id).all()]


def test_rollup_groups_by_hour_and_recomputes_the_current_one(db, peers):
    a, b, _ = peers
    _sample(db, a, T0 + timedelta(minutes=5), 100, 10)
    _sample(db, a, T0 + timedelta(minutes=6), 200, 20, connected=False)
    _sample(db, b, T0 + timedelta(minutes=7), 1, 1)
    _sample(db, a, T0 + timedelta(hours=1, minutes=1), 5, 5)
    db.commit()
    pm.rollup(db, T0 + timedelta(hours=1, minutes=2))
    h1 = T0 + timedelta(hours=1)
    assert _hourly(db) == [(a.id, T0, 300, 30, 1, 2), (b.id, T0, 1, 1, 1, 1), (a.id, h1, 5, 5, 1, 1)]

    _sample(db, a, T0 + timedelta(hours=1, minutes=3), 7, 0)
    db.commit()
    pm.rollup(db, T0 + timedelta(hours=1, minutes=4))  # the current hour again: no duplicates
    assert _hourly(db)[-1] == (a.id, h1, 12, 5, 2, 2)
    assert len(_hourly(db)) == 3


def test_rollup_with_no_samples_is_a_no_op(db, peers):
    pm.rollup(db, T0)
    assert _hourly(db) == []


def test_purge_keeps_48h_raw_and_30_days_hourly(db, peers):
    a, _, _ = peers
    now = T0
    _sample(db, a, now - timedelta(hours=49))
    _sample(db, a, now - timedelta(hours=47))
    db.add(PeerMetricHourly(peer_id=a.id, hour=now - timedelta(days=31), rx_bytes=1, tx_bytes=1,
                            connected_samples=1, samples=1))
    db.add(PeerMetricHourly(peer_id=a.id, hour=now - timedelta(days=29), rx_bytes=1, tx_bytes=1,
                            connected_samples=1, samples=1))
    db.commit()
    pm.purge(db, now)
    assert [r.ts for r in db.query(PeerMetricSample).all()] == [now - timedelta(hours=47)]
    assert [h.hour for h in db.query(PeerMetricHourly).all()] == [now - timedelta(days=29)]


def test_tick_samples_rolls_up_and_purges(db, peers, monkeypatch):
    a, _, _ = peers
    _sample(db, a, T0 - timedelta(hours=50))
    db.commit()
    s = pm.Sampler()
    s.tick(db, {"ka": _st("ka", 10, 10)}, T0)
    s.tick(db, {"ka": _st("ka", 30, 20)}, T0 + timedelta(seconds=60))
    assert _rows(db, a.id) == [(0, 0, True), (20, 10, True)]
    assert _hourly(db) == [(a.id, T0, 20, 10, 2, 2)]


def test_history_goes_with_the_device():
    # ON DELETE CASCADE (SQLite runs with foreign_keys=ON, see app.database): no cleanup code needed.
    for model in (PeerMetricSample, PeerMetricHourly):
        (fk,) = model.__table__.c.peer_id.foreign_keys
        assert fk.ondelete == "CASCADE" and fk.column.table.name == "peers"


# ── API ──────────────────────────────────────────────────────────────────────

from tests.test_flow_logs import _org_admin, _superadmin  # noqa: E402

NOW = T0 + timedelta(minutes=30, seconds=30)  # 10:30:30


@pytest.fixture
def api(client, db, peers, monkeypatch):
    from app.models.organization import Organization
    from app.services import wg_service

    monkeypatch.setattr(pm, "_now", lambda: NOW)
    monkeypatch.setattr(wg_service, "get_peer_statuses",
                        lambda *a, **k: {"ka": PeerStatus("ka", None, 1734340000, 9, 9, True)})
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.commit()
    _as(client, _superadmin(db))
    return client


def _as(client, user):
    from tests.test_overlays import _as as login
    login(client, user)


def test_metrics_1h_uses_raw_samples(api, db, peers):
    a, b, _ = peers
    _sample(db, b, T0)  # first data on this server: 10:00:00
    _sample(db, a, T0 + timedelta(minutes=29, seconds=10), 100, 10)
    _sample(db, a, T0 + timedelta(minutes=30, seconds=5), 50, 5)
    _sample(db, a, T0 + timedelta(minutes=31), 999, 999, connected=False)  # after the range
    db.commit()
    r = api.get(f"/api/peers/{a.id}/metrics", params={"range": "1h"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["range"] == "1h" and body["bucket_seconds"] == 60 and body["sample_interval"] == 60
    buckets = body["buckets"]
    assert len(buckets) == 60
    assert buckets[-1]["ts"].startswith("2026-12-16T10:30:00")
    assert buckets[0]["ts"].startswith("2026-12-16T09:31:00")
    assert (buckets[-1]["rx"], buckets[-1]["tx"], buckets[-1]["connected_ratio"]) == (50, 5, 1.0)
    assert (buckets[-2]["rx"], buckets[-2]["connected_ratio"]) == (100, 1.0)
    assert buckets[-3]["connected_ratio"] == 0.0
    assert buckets[0]["connected_ratio"] is None  # before the first stored sample: no data, not "offline"
    assert body["totals"]["rx"] == 150 and body["totals"]["tx"] == 15
    assert body["totals"]["connected_ratio"] == pytest.approx(2 * 60 / 1830, abs=1e-4)
    assert body["last_handshake"] == 1734340000
    assert body["last_connected_at"].startswith("2026-12-16T10:30:05")


def test_metrics_24h_buckets(api, db, peers):
    a, _, _ = peers
    _sample(db, a, T0 - timedelta(hours=20), 7, 3)
    db.commit()
    body = api.get(f"/api/peers/{a.id}/metrics", params={"range": "24h"}).json()
    assert body["bucket_seconds"] == 1800 and len(body["buckets"]) == 48
    assert body["totals"]["rx"] == 7


def test_metrics_7d_and_30d_use_hourly_rollups(api, db, peers):
    a, _, _ = peers
    for hours_ago, rx in ((1, 10), (30, 20), (24 * 10, 40)):
        db.add(PeerMetricHourly(peer_id=a.id, hour=T0 - timedelta(hours=hours_ago), rx_bytes=rx, tx_bytes=1,
                                connected_samples=60, samples=60))
    _sample(db, a, T0 - timedelta(hours=1), 999, 999)  # raw samples are not read beyond 24 h
    db.commit()
    week = api.get(f"/api/peers/{a.id}/metrics", params={"range": "7d"}).json()
    assert week["bucket_seconds"] == 21600 and len(week["buckets"]) == 28
    assert week["totals"]["rx"] == 30 and week["totals"]["tx"] == 2
    month = api.get(f"/api/peers/{a.id}/metrics", params={"range": "30d"}).json()
    assert month["bucket_seconds"] == 86400 and len(month["buckets"]) == 30
    assert month["totals"]["rx"] == 70
    assert month["buckets"][0]["connected_ratio"] is None
    assert month["last_connected_at"].startswith("2026-12-16T09:00:00")


def test_metrics_default_range_and_validation(api, db, peers):
    a, _, _ = peers
    assert api.get(f"/api/peers/{a.id}/metrics").json()["range"] == "24h"
    assert api.get(f"/api/peers/{a.id}/metrics", params={"range": "2y"}).status_code == 422
    assert api.get("/api/peers/9999/metrics").status_code == 404


def test_metrics_scoped_by_org(api, db, peers):
    a, _, _ = peers
    _as(api, _org_admin(db, "otra-admin", 2))
    assert api.get(f"/api/peers/{a.id}/metrics").status_code == 404
    a.org_id = 2
    db.commit()
    assert api.get(f"/api/peers/{a.id}/metrics").status_code == 200


def test_metrics_without_data(api, db, peers):
    a, _, _ = peers
    body = api.get(f"/api/peers/{a.id}/metrics", params={"range": "1h"}).json()
    assert all(b["connected_ratio"] is None and b["rx"] == 0 for b in body["buckets"])
    assert body["totals"] == {"rx": 0, "tx": 0, "connected_ratio": None}
    assert body["last_connected_at"] is None


def test_device_list_has_24h_totals(api, db, peers):
    a, b, _ = peers
    db.add(PeerMetricHourly(peer_id=a.id, hour=T0, rx_bytes=5, tx_bytes=6, connected_samples=1, samples=1))
    db.add(PeerMetricHourly(peer_id=a.id, hour=T0 - timedelta(hours=23), rx_bytes=1, tx_bytes=1,
                            connected_samples=1, samples=1))
    db.add(PeerMetricHourly(peer_id=a.id, hour=T0 - timedelta(hours=24), rx_bytes=100, tx_bytes=100,
                            connected_samples=1, samples=1))  # 24 hourly rows: this one is out
    db.commit()
    rows = {p["id"]: p for p in api.get("/api/peers").json()}
    assert (rows[a.id]["rx_24h"], rows[a.id]["tx_24h"]) == (6, 7)
    assert (rows[b.id]["rx_24h"], rows[b.id]["tx_24h"]) == (0, 0)
