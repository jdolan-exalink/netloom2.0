"""`GET /api/v1/client/events`: WebSocket with real-time hints for the caller's devices.

Authentication: the client access token (audience ``netloom-client``) in
``Authorization: Bearer`` or, for browsers/WebViews that cannot set headers on a WebSocket,
in ``?token=``. The query string is redacted from the server logs (``app.utils.log_redact``).
Optional ``?peer_id=N`` narrows the stream to one of the caller's devices.

Messages (JSON text frames, server -> client):
  {"type": "hello", "peers": [{"peer_id": 7, "revision": 12}], "ping_interval": 25}
  {"type": "config_changed", "peer_id": 7, "revision": 13}
  {"type": "mesh_changed", "peer_id": 7}
  {"type": "session_revoked", "peer_id": 7 | null, "reason": "..."}   then close 4401
  {"type": "ping", "ts": "..."}
Close codes (sent after accepting, also for rejected handshakes): 4401 token missing/invalid/expired
or session revoked, 4403 peer_id not yours, 4408 replaced by a newer socket of the same user (more
than MAX_SOCKETS_PER_USER open).
Whatever the client sends is ignored. Events are hints: polling stays the source of truth.
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.database import get_db
from app.models.peer import Peer
from app.models.user import User
from app.services import client_events
from app.services.auth_service import CLIENT, decode_token, token_predates_revocation

router = APIRouter(prefix="/api/v1/client", tags=["client-sync"])

PING_INTERVAL = 25  # seconds; module-level so tests can shorten it
CLOSE_UNAUTHORIZED = 4401
CLOSE_FORBIDDEN = 4403
CLOSE_REPLACED = 4408


def _token(ws: WebSocket) -> str | None:
    auth = ws.headers.get("authorization") or ""
    scheme, _, value = auth.partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        return value.strip()
    return ws.query_params.get("token") or None


def _lookup(db: Session, payload: dict) -> tuple[User | None, list[tuple[int, int]]]:
    try:
        user = db.query(User).filter(User.id == int(payload["sub"]), User.is_active == True).first()  # noqa: E712
        if not user or token_predates_revocation(user, payload):
            return None, []
        rows = (
            db.query(Peer.id, Peer.config_revision)
            .filter(Peer.user_id == user.id, Peer.peer_type != "server", Peer.revoked_at.is_(None))
            .order_by(Peer.id)
            .all()
        )
        return user, [(pid, rev or 0) for pid, rev in rows]
    finally:
        # A socket lives for hours: do not keep a pooled connection checked out meanwhile.
        db.rollback()


@router.websocket("/events")
async def client_events_socket(ws: WebSocket, peer_id: int | None = None, db: Session = Depends(get_db)):
    # Rejections accept first and then close with a 44xx code: a handshake refused with an HTTP
    # status is opaque to browsers/WebViews, a close code is not.
    token = _token(ws)
    payload = decode_token(token, CLIENT) if token else None
    if payload is None:
        return await _refuse(ws, CLOSE_UNAUTHORIZED)
    user, peers = await run_in_threadpool(_lookup, db, payload)
    if user is None:
        return await _refuse(ws, CLOSE_UNAUTHORIZED)
    peer_ids = {pid for pid, _ in peers}
    if peer_id is not None and peer_id not in peer_ids:
        return await _refuse(ws, CLOSE_FORBIDDEN)

    sub = client_events.Subscription(user.id, peer_ids, peer_id, asyncio.get_running_loop())
    client_events.bus.subscribe(sub)
    try:
        await ws.accept()
        await ws.send_json({
            "type": "hello",
            "peers": [{"peer_id": pid, "revision": rev} for pid, rev in peers if peer_id in (None, pid)],
            "ping_interval": PING_INTERVAL,
        })
        reader = asyncio.create_task(_drain(ws))
        writer = asyncio.create_task(_pump(ws, sub, float(payload["exp"])))
        done, pending = await asyncio.wait({reader, writer}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in pending:
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
    except WebSocketDisconnect:
        pass
    finally:
        client_events.bus.unsubscribe(sub)


async def _refuse(ws: WebSocket, code: int) -> None:
    await ws.accept()
    await ws.close(code=code)


async def _drain(ws: WebSocket) -> None:
    """Read (and ignore) client frames until it goes away."""
    try:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                return
    except (WebSocketDisconnect, RuntimeError):
        return


def _ends(sub: client_events.Subscription, ev: dict) -> bool:
    """A revoked session closes the socket; one device of several only stops being watched."""
    if ev["peer_id"] is None or sub.only_peer is not None:
        return True
    sub.peer_ids.discard(ev["peer_id"])
    return not sub.peer_ids


async def _pump(ws: WebSocket, sub: client_events.Subscription, expires_at: float) -> None:
    """Send events and pings until the token expires, the session is revoked or the socket is
    replaced. Expiry is checked before every message, not only when idle."""
    try:
        while True:
            left = expires_at - time.time()
            if left <= 0:  # the access token expired: the client reconnects with a fresh one
                await ws.close(code=CLOSE_UNAUTHORIZED)
                return
            try:
                ev = await asyncio.wait_for(sub.queue.get(), timeout=min(PING_INTERVAL, left))
            except asyncio.TimeoutError:
                if time.time() < expires_at:
                    await ws.send_json({"type": "ping", "ts": datetime.now(timezone.utc).isoformat()})
                continue
            if ev["type"] == client_events.EVICTED:
                await ws.close(code=CLOSE_REPLACED)
                return
            if time.time() >= expires_at:
                continue  # closed at the top of the loop, without sending this event
            for msg in sub.messages(ev):
                await ws.send_json(msg)
            if ev["type"] == client_events.SESSION_REVOKED and _ends(sub, ev):
                await ws.close(code=CLOSE_UNAUTHORIZED)
                return
    except (WebSocketDisconnect, RuntimeError):
        return
