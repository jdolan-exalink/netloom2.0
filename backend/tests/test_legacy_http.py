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
