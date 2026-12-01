"""The legacy HTTP client API (7771) can be switched on/off at runtime from Ajustes."""
from app.legacy_http import LegacyHttpListener


class FakeServer:
    def __init__(self):
        self.should_exit = False
        self.ran = 0

    def run(self):
        self.ran += 1


def test_off_by_default_and_idempotent_start_stop():
    made = []

    def factory(host, port):
        made.append((host, port))
        return FakeServer()

    lst = LegacyHttpListener(factory=factory, start_thread=lambda target: target())
    assert lst.running is False
    lst.configure(host="0.0.0.0", port=7771)
    lst.set_enabled(True)
    lst.set_enabled(True)
    assert lst.running is True
    assert made == [("0.0.0.0", 7771)]
    server = lst._server
    lst.set_enabled(False)
    assert server.should_exit is True
    assert lst.running is False


def test_not_configured_means_no_listener():
    """Outside app.serve (tests, uvicorn dev) the switch only stores the flag."""
    lst = LegacyHttpListener(factory=lambda h, p: FakeServer(), start_thread=lambda target: target())
    lst.set_enabled(True)
    assert lst.running is False


def test_new_server_config_keeps_7771_off(db):
    from app.models.server_config import ServerConfig
    from app.services.auth_service import create_server_config
    create_server_config(db)
    assert db.query(ServerConfig).first().api_http_enabled is False


def test_port_change_restarts_a_running_listener_on_the_new_port():
    made = []

    def factory(host, port):
        made.append(port)
        return FakeServer()

    lst = LegacyHttpListener(factory=factory, start_thread=lambda target: target())
    lst.configure(host="0.0.0.0", port=7771)
    lst.set_enabled(True)
    old = lst._server
    lst.set_port(7781)
    assert old.should_exit is True
    assert made == [7771, 7781]
    assert lst.running is True


def test_port_change_while_off_only_remembers_it():
    made = []
    lst = LegacyHttpListener(factory=lambda h, p: made.append(p) or FakeServer(), start_thread=lambda target: target())
    lst.configure(host="0.0.0.0", port=7771)
    lst.set_port(7781)
    lst.set_enabled(True)
    assert made == [7781]


def test_https_listener_uses_tls_files():
    from app.legacy_http import ManagedListener
    seen = {}

    def factory(host, port, tls):
        seen.update(port=port, tls=tls)
        return FakeServer()

    lst = ManagedListener("Client API HTTPS", factory=lambda h, p: factory(h, p, True), start_thread=lambda t: t())
    lst.configure("0.0.0.0", 7772)
    lst.set_enabled(True)
    assert seen == {"port": 7772, "tls": True}


def test_server_config_rejects_bad_or_clashing_ports():
    import pytest
    from pydantic import ValidationError
    from app.schemas.system import ServerConfigUpdate
    for bad in (0, 70000, 7776, 7777, 51820):
        with pytest.raises(ValidationError):
            ServerConfigUpdate(api_https_port=bad)
    with pytest.raises(ValidationError):
        ServerConfigUpdate(api_http_port=7772, api_https_port=7772)
    assert ServerConfigUpdate(api_https_port=8443, api_http_port=8080).api_https_port == 8443
