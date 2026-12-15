"""Real-time events for client devices (`GET /api/v1/client/events`, a WebSocket).

Events are hints: "your configuration changed, fetch it now" instead of waiting for the next
poll. Polling (`/config/version`, `/config/delta`, `/mesh`) stays the source of truth, so a
lost event only costs the usual polling delay.

Where events come from
  * SQLAlchemy session hooks (registered on import, see ``app.database``) watch every flush:
    ``peers.config_revision`` bumps -> ``config_changed``; a peer revoked, disabled or deleted,
    or its user deactivated -> ``session_revoked``; mesh/firewall switched in ``server_config``
    -> ``mesh_changed`` for everyone. Services add the rest with :func:`emit` (token revocation,
    permission changes, mesh candidates).
  * Nothing is delivered before the transaction commits, and nothing at all if it rolls back.

Fan-out
  * In-process: every open socket has a :class:`Subscription` with its own asyncio queue; the
    bus hands events over with ``call_soon_threadsafe`` (the dashboard and client API servers
    run in different threads, each with its own event loop).
  * PostgreSQL (HA): each flush that produced events also runs ``pg_notify`` in the same
    transaction, so the notification goes out only on commit. Every process LISTENs on a
    dedicated connection (started with the first subscriber) and delivers what other nodes
    sent; its own notifications are skipped (they were already delivered locally).
"""
from __future__ import annotations

import asyncio
import json
import logging
import select
import threading
import uuid

from sqlalchemy import event, inspect as sa_inspect, text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

CHANNEL = "netloom_client_events"
NODE_ID = uuid.uuid4().hex  # identifies this process in NOTIFY payloads
QUEUE_SIZE = 256  # per socket; when full, events are dropped (the client still polls)
MAX_SOCKETS_PER_USER = 8  # per process; opening one more closes the user's oldest socket

CONFIG_CHANGED = "config_changed"
MESH_CHANGED = "mesh_changed"
SESSION_REVOKED = "session_revoked"
EVICTED = "_evicted"  # internal: tells a socket's pump that a newer socket replaced it

_PENDING = "netloom_client_events"  # key in Session.info


def make_event(type_: str, user_id: int | None, peer_id: int | None = None, **data) -> dict:
    """``user_id=None`` is a broadcast: every socket gets it once per peer it watches."""
    return {"type": type_, "user_id": user_id, "peer_id": peer_id, "data": data}


class Subscription:
    """One open socket: a user, the peers it watches and a queue on the socket's event loop."""

    def __init__(self, user_id: int, peer_ids: set[int], only_peer: int | None,
                 loop: asyncio.AbstractEventLoop):
        self.user_id = user_id
        self.peer_ids = set(peer_ids)
        self.only_peer = only_peer
        self.loop = loop
        self.queue: asyncio.Queue = asyncio.Queue(QUEUE_SIZE)

    def wants(self, ev: dict) -> bool:
        if ev["user_id"] is None:
            return True
        if ev["user_id"] != self.user_id:
            return False
        return ev["peer_id"] is None or self.only_peer is None or ev["peer_id"] == self.only_peer

    def messages(self, ev: dict) -> list[dict]:
        """What goes on the wire for one bus event (broadcasts fan out per watched peer)."""
        if ev["user_id"] is None:
            peers = [self.only_peer] if self.only_peer is not None else sorted(self.peer_ids)
            return [{"type": ev["type"], "peer_id": p, **ev["data"]} for p in peers]
        return [{"type": ev["type"], "peer_id": ev["peer_id"], **ev["data"]}]

    def _put(self, ev: dict) -> None:
        try:
            self.queue.put_nowait(ev)
        except asyncio.QueueFull:
            pass  # a slow client loses hints, not data: it still polls

    def _evict(self) -> None:
        while True:  # make room: the eviction must get through even on a full queue
            try:
                self.queue.put_nowait(make_event(EVICTED, self.user_id))
                return
            except asyncio.QueueFull:
                self.queue.get_nowait()


class EventBus:
    def __init__(self):
        self._subs: set[Subscription] = set()
        self._order: list[Subscription] = []  # subscription order, oldest first
        self._lock = threading.Lock()
        self._listener: _PgListener | None = None

    def subscribe(self, sub: Subscription) -> None:
        """Add ``sub``; past MAX_SOCKETS_PER_USER the user's oldest sockets are told to close."""
        with self._lock:
            self._subs.add(sub)
            self._order.append(sub)
            mine = [s for s in self._order if s.user_id == sub.user_id]
            evicted = mine[: max(0, len(mine) - MAX_SOCKETS_PER_USER)]
            for old in evicted:
                self._subs.discard(old)
                self._order.remove(old)
        for old in evicted:
            try:
                old.loop.call_soon_threadsafe(old._evict)
            except RuntimeError:
                pass
        self._ensure_listener()

    def unsubscribe(self, sub: Subscription) -> None:
        with self._lock:
            self._subs.discard(sub)
            if sub in self._order:
                self._order.remove(sub)

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subs)

    def dispatch(self, events: list[dict]) -> None:
        """Hand events to the local sockets. Thread-safe, never raises."""
        with self._lock:
            subs = list(self._subs)
        for ev in events:
            for sub in subs:
                if not sub.wants(ev):
                    continue
                try:
                    sub.loop.call_soon_threadsafe(sub._put, ev)
                except RuntimeError:  # the socket's loop is gone
                    self.unsubscribe(sub)

    def _ensure_listener(self) -> None:
        from app.database import engine
        if engine.dialect.name != "postgresql":
            return
        with self._lock:
            if self._listener is None:
                self._listener = _PgListener(engine, self.dispatch)
                self._listener.start()


bus = EventBus()


# --- PostgreSQL LISTEN/NOTIFY --------------------------------------------------------------

def _notify(conn, events: list[dict]) -> None:
    payload = json.dumps({"origin": NODE_ID, "events": events}, separators=(",", ":"))
    if len(payload) > 7900:  # NOTIFY payloads are capped at 8000 bytes: split the batch
        half = len(events) // 2
        if half:
            _notify(conn, events[:half])
            _notify(conn, events[half:])
        return
    conn.execute(text("SELECT pg_notify(:c, :p)"), {"c": CHANNEL, "p": payload})


class _PgListener(threading.Thread):
    """LISTENs on a dedicated autocommit connection and re-dispatches other nodes' events.
    Reconnects forever; events sent while disconnected are lost (clients keep polling)."""

    KEEPALIVE = 25  # also bounds how long stop() takes

    def __init__(self, engine, deliver):
        super().__init__(name="client-events-listener", daemon=True)
        self.engine = engine
        self.deliver = deliver
        self.node_id = NODE_ID
        self.stopped = threading.Event()
        self.listening = threading.Event()

    def on_payload(self, payload: str) -> None:
        try:
            msg = json.loads(payload)
        except ValueError:
            return
        if msg.get("origin") == self.node_id:
            return
        events = [e for e in msg.get("events") or [] if isinstance(e, dict) and "type" in e]
        if events:
            self.deliver(events)

    def run(self) -> None:
        import psycopg

        # Build the libpq URL from the engine without ever logging it (it holds the password).
        dsn = self.engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
        while not self.stopped.is_set():
            try:
                with psycopg.connect(dsn, autocommit=True) as conn:
                    conn.add_notify_handler(lambda n: self.on_payload(n.payload))
                    conn.execute(f"LISTEN {CHANNEL}")
                    self.listening.set()
                    logger.info("Client events: listening for other nodes")
                    while not self.stopped.is_set():
                        select.select([conn.fileno()], [], [], self.KEEPALIVE)
                        conn.execute("SELECT 1")  # runs the notify handlers; detects a dead link
            except Exception as exc:  # noqa: BLE001
                self.listening.clear()
                logger.warning("Client events: LISTEN connection lost (%s); retrying in 5 s",
                               type(exc).__name__)
                self.stopped.wait(5)

    def stop(self) -> None:
        self.stopped.set()


# --- Session hooks ---------------------------------------------------------------------------

def _pending(session: Session) -> list[dict]:
    return session.info.setdefault(_PENDING, [])


def _queue(session: Session, events: list[dict]) -> None:
    if not events:
        return
    try:
        conn = session.connection()  # starts the transaction the events belong to
    except Exception:  # noqa: BLE001
        logger.warning("Client events: no transaction to attach events to", exc_info=True)
        return
    _pending(session).extend(events)
    try:
        if conn.dialect.name == "postgresql":
            _notify(conn, events)  # transactional: sent on commit, dropped on rollback
    except Exception:  # noqa: BLE001  (events are hints: never break the caller's transaction)
        logger.warning("Client events: could not queue NOTIFY", exc_info=True)


def emit(db: Session, type_: str, user_id: int | None, peer_id: int | None = None, **data) -> None:
    """Queue an event on ``db``; it is delivered when ``db`` commits."""
    _queue(db, [make_event(type_, user_id, peer_id, **data)])


def _changed(state, attr: str):
    """(old, new) if ``attr`` changed in this flush, else None."""
    hist = state.attrs[attr].history
    if not hist.added:
        return None
    old = hist.deleted[0] if hist.deleted else None
    new = hist.added[0]
    return None if old == new else (old, new)


def _collect(session: Session) -> list[dict]:
    from app.models.peer import Peer
    from app.models.server_config import ServerConfig
    from app.models.user import User

    events: list[dict] = []
    for obj in session.dirty:
        if isinstance(obj, Peer):
            state = sa_inspect(obj)
            owner = _changed(state, "user_id")
            if owner and owner[0] is not None:
                # The device moved to another user (or to none): the old owner stops watching it.
                events.append(make_event(SESSION_REVOKED, owner[0], obj.id, reason="device_reassigned"))
            if obj.user_id is None:
                continue
            rev = _changed(state, "config_revision")
            if rev and rev[1] is not None:
                events.append(make_event(CONFIG_CHANGED, obj.user_id, obj.id, revision=rev[1]))
            revoked = _changed(state, "revoked_at")
            enabled = _changed(state, "is_enabled")
            if (revoked and revoked[1] is not None) or (enabled and enabled[1] is False):
                events.append(make_event(SESSION_REVOKED, obj.user_id, obj.id,
                                         reason="device_revoked" if revoked else "device_disabled"))
        elif isinstance(obj, User):
            active = _changed(sa_inspect(obj), "is_active")
            if active and active[1] is False:
                events.append(make_event(SESSION_REVOKED, obj.id, None, reason="user_disabled"))
        elif isinstance(obj, ServerConfig):
            state = sa_inspect(obj)
            if _changed(state, "mesh_enabled") or _changed(state, "firewall_enabled"):
                events.append(make_event(MESH_CHANGED, None, None))
    for obj in session.deleted:
        if isinstance(obj, Peer) and obj.user_id is not None:
            events.append(make_event(SESSION_REVOKED, obj.user_id, obj.id, reason="device_deleted"))
    return events


@event.listens_for(Session, "after_flush")
def _after_flush(session, flush_context):  # noqa: ARG001
    try:
        events = _collect(session)
    except Exception:  # noqa: BLE001
        logger.warning("Client events: could not inspect the flush", exc_info=True)
        return
    _queue(session, events)


@event.listens_for(Session, "after_commit")
def _after_commit(session):
    events = session.info.pop(_PENDING, None)
    if events:
        bus.dispatch(events)


@event.listens_for(Session, "after_rollback")
def _after_rollback(session):
    session.info.pop(_PENDING, None)


@event.listens_for(Session, "after_transaction_end")
def _after_transaction_end(session, transaction):
    # A transaction that ended without a commit (e.g. the session was closed) must not leak
    # its events into the session's next transaction. After a commit the list is already gone.
    if transaction.parent is None:
        session.info.pop(_PENDING, None)
