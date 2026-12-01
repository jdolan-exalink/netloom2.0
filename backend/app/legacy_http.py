"""Runtime switch for the legacy plain-HTTP client API (port 7771).

NetLoom 2.0 serves the client API over HTTPS (7772). 7771 only exists to migrate 1.x
clients and is insecure (tokens and WireGuard private keys travel in clear text), so
it is off unless an admin turns it on in Ajustes or via NETLOOM_CLIENT_API_HTTP_ENABLED.

`app.serve` configures the listener at startup; the system router flips it when the
setting changes. Outside `app.serve` (tests, `uvicorn app.main` in development) there is
no listener to manage and the flag is only stored.
"""
from __future__ import annotations

import logging
import threading
from typing import Any, Callable

logger = logging.getLogger(__name__)

ServerFactory = Callable[[str, int], Any]


def _uvicorn_factory(host: str, port: int) -> Any:
    import uvicorn

    from app.serve import LOGGING_CONFIG

    config = uvicorn.Config("app.client_app:app", host=host, port=port, workers=1, loop="asyncio", log_config=LOGGING_CONFIG)
    return uvicorn.Server(config)


def _thread_start(target: Callable[[], None]) -> None:
    threading.Thread(target=target, daemon=True, name="legacy-http-7771").start()


class LegacyHttpListener:
    def __init__(self, factory: ServerFactory = _uvicorn_factory, start_thread: Callable[[Callable[[], None]], None] = _thread_start):
        self._factory = factory
        self._start_thread = start_thread
        self._lock = threading.Lock()
        self._addr: tuple[str, int] | None = None
        self._server: Any = None

    def configure(self, host: str, port: int) -> None:
        """Called by app.serve: from now on set_enabled() really opens/closes the port."""
        self._addr = (host, port)

    @property
    def running(self) -> bool:
        return self._server is not None

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            if self._addr is None:
                return
            if enabled and self._server is None:
                host, port = self._addr
                logger.warning("Legacy HTTP client API ENABLED on http://%s:%s — traffic is not encrypted", host, port)
                print(f"==> WARNING: legacy client API HTTP enabled on http://{host}:{port} (insecure)")
                self._server = self._factory(host, port)
                self._start_thread(self._server.run)
            elif not enabled and self._server is not None:
                logger.warning("Legacy HTTP client API disabled")
                print("==> Legacy client API HTTP disabled")
                self._server.should_exit = True
                self._server = None


listener = LegacyHttpListener()
