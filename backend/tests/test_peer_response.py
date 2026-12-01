"""PeerResponse exposes what the Equipos screen needs to show three separate states."""
from datetime import datetime, timezone
from types import SimpleNamespace

from app.models.peer import Peer
from app.models.user import User
from app.schemas.peer import PeerResponse


def _peer(db, **kw):
    p = Peer(name="lucia-laptop", peer_type="roadwarrior", private_key="k", public_key="pk", assigned_ip="100.169.0.14/32", **kw)
    db.add(p)
    db.commit()
    return p


def test_exposes_last_seen_handshake_and_owner(db):
    user = User(username="lucia", password_hash="x")
    db.add(user)
    db.commit()
    seen = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    peer = _peer(db, user_id=user.id, last_seen_at=seen)
    wg = SimpleNamespace(is_online=True, last_handshake=1_700_000_000, rx_bytes=0, tx_bytes=0, endpoint=None)
    r = PeerResponse.from_orm_peer(peer, db=db, wg_status=wg)
    assert r.last_seen_at is not None and r.last_seen_at.startswith("2026-11-30T12:00:00")
    assert r.last_handshake == 1_700_000_000
    assert r.owner == "lucia"


def test_defaults_when_never_seen(db):
    r = PeerResponse.from_orm_peer(_peer(db), db=db)
    assert r.last_seen_at is None
    assert r.last_handshake == 0
    assert r.owner is None


def test_naive_db_datetimes_are_sent_as_utc(db):
    """SQLite returns naive datetimes; the browser must not read them as local time."""
    peer = _peer(db, last_seen_at=datetime(2026, 11, 30, 12, 0))
    r = PeerResponse.from_orm_peer(peer, db=db)
    assert r.last_seen_at == "2026-11-30T12:00:00+00:00"
