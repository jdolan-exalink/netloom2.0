"""Client API listeners that Ajustes can change at runtime.

- HTTPS client API (default 7772): always on when TLS is enabled; its port can change.
- Legacy plain-HTTP client API (default 7771): off by default and insecure (credentials and
  WireGuard private keys travel in clear text); only for migrating 1.x clients.

`app.serve` configures both at startup; the system router calls set_enabled()/set_port()
when the setting changes. Outside `app.serve` (tests, `uvicorn app.main` in development)
nothing is configured and the calls only store the values.
"""
from __future__ import annotations

import logging
import threading
from typing import Any, Callable

logger = logging.getLogger(__name__)

ServerFactory = Callable[[str, int], Any]


def make_uvicorn_factory(tls: bool) -> ServerFactory:
    def factory(host: str, port: int) -> Any:
        import uvicorn

        from app.config import settings
        from app.serve import LOGGING_CONFIG

        kwargs = {"ssl_keyfile": settings.tls_key_path, "ssl_certfile": settings.tls_cert_path} if tls else {}
        config = uvicorn.Config("app.client_app:app", host=host, port=port, workers=1, loop="asyncio",
                                log_config=LOGGING_CONFIG, **kwargs)
        return uvicorn.Server(config)

    return factory


def _thread_start(target: Callable[[], None]) -> None:
    threading.Thread(target=target, daemon=True).start()


class ManagedListener:
    def __init__(self, name: str, factory: ServerFactory, start_thread: Callable[[Callable[[], None]], None] = _thread_start,
                 insecure: bool = False):
        self.name = name
        self._factory = factory
        self._start_thread = start_thread
        self._insecure = insecure
        self._lock = threading.Lock()
        self._host: str | None = None
        self._port: int | None = None
        self._enabled = False
        self._server: Any = None

    def configure(self, host: str, port: int) -> None:
        """Called by app.serve: from now on the listener really opens/closes its port."""
        self._host, self._port = host, port

    @property
    def running(self) -> bool:
        return self._server is not None

    @property
    def port(self) -> int | None:
        return self._port

    def _start(self) -> None:
        scheme = "http" if self._insecure else "https"
        msg = f"==> {self.name} on {scheme}://{self._host}:{self._port}"
        if self._insecure:
            msg = "==> WARNING: " + msg[4:] + " (insecure, not encrypted)"
            logger.warning(msg)
        print(msg)
        self._server = self._factory(self._host, self._port)
        self._start_thread(self._server.run)

    def _stop(self) -> None:
        print(f"==> {self.name} stopped")
        self._server.should_exit = True
        self._server = None

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            self._enabled = enabled
            if self._host is None:
                return
            if enabled and self._server is None:
                self._start()
            elif not enabled and self._server is not None:
                self._stop()

    def set_port(self, port: int) -> None:
        with self._lock:
            if port == self._port:
                return
            self._port = port
            if self._host is not None and self._server is not None:
                self._stop()
                self._start()


class LegacyHttpListener(ManagedListener):
    def __init__(self, factory: ServerFactory | None = None, start_thread: Callable[[Callable[[], None]], None] = _thread_start):
        super().__init__("Legacy client API HTTP", factory or make_uvicorn_factory(tls=False), start_thread, insecure=True)


listener = LegacyHttpListener()
https_listener = ManagedListener("Client API HTTPS", make_uvicorn_factory(tls=True))
