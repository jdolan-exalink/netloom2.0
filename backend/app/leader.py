"""Leader election for the background loops (route watcher, router auto-sync, alerts).

With two hubs sharing one PostgreSQL database (active/passive), only one of them may
apply WireGuard/iptables/router changes. The leader is whoever holds a PostgreSQL
session-level advisory lock on a dedicated connection; if that node dies, its session
ends, the lock is released and the other node takes over on its next tick.

On SQLite there is a single node by definition, so it is always the leader.
"""
from __future__ import annotations

import logging
import threading
from contextlib import contextmanager

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

logger = logging.getLogger(__name__)

# Arbitrary, stable 64-bit key ("NETLOOM" in ASCII) shared by every node.
LEADER_LOCK_KEY = 0x4E45544C4F4F4D


class LeaderElection:
    def __init__(self, engine: Engine, key: int = LEADER_LOCK_KEY):
        self.engine = engine
        self.key = key
        self._conn: Connection | None = None
        self._leader = False
        self._mutex = threading.Lock()

    @property
    def enabled(self) -> bool:
        return self.engine.dialect.name == "postgresql"

    @property
    def current(self) -> bool:
        """The outcome of the last check, without touching the database (for /health)."""
        return True if not self.enabled else self._leader

    def is_leader(self) -> bool:
        """True if this node should run the background loops. Never raises."""
        if not self.enabled:
            return True
        with self._mutex:
            was_leader = self._leader
            try:
                self._leader = self._check()
            except Exception:
                logger.warning("Leader election: database unreachable, acting as passive node", exc_info=True)
                self._drop_connection()
                self._leader = False
            if self._leader != was_leader:
                logger.warning("Leader election: this node is now %s", "ACTIVE (leader)" if self._leader else "PASSIVE")
            return self._leader

    def _check(self) -> bool:
        if self._conn is None or self._conn.closed:
            self._leader = False
            self._conn = self.engine.connect().execution_options(isolation_level="AUTOCOMMIT")
        if self._leader:
            # Still alive means the session, and with it the lock, is still ours.
            self._conn.execute(text("SELECT 1"))
            return True
        return bool(self._conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": self.key}).scalar())

    def _drop_connection(self) -> None:
        if self._conn is not None:
            try:
                self._conn.invalidate()  # never hand a possibly-locked session back to the pool
                self._conn.close()
            except Exception:
                pass
        self._conn = None

    def release(self) -> None:
        with self._mutex:
            if self._conn is not None and self._leader:
                try:
                    self._conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": self.key})
                except Exception:
                    pass
            self._drop_connection()
            self._leader = False


# Serializes first-start seeding (admin user, server keypair, VPN server peer) across nodes.
BOOTSTRAP_LOCK_KEY = 0x4E4C424F4F54  # "NLBOOT"


@contextmanager
def bootstrap_lock(engine: Engine):
    """Two nodes starting at once on an empty PostgreSQL database must not both create the
    admin user or, worse, two server keypairs: hold a session advisory lock while seeding.
    No-op on SQLite (single node)."""
    if engine.dialect.name != "postgresql":
        yield
        return
    with engine.connect() as conn:
        conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": BOOTSTRAP_LOCK_KEY})
        conn.commit()
        try:
            yield
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": BOOTSTRAP_LOCK_KEY})
            conn.commit()
