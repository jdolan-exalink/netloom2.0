"""Listener selection for NetLoom 2.0 (client API on HTTPS 7772, HTTP 7771 opt-in)."""
import pytest

from app.config import Settings
from app.serve import build_server_specs, tls_sans


def _ports(cfg):
    return {(s.app, s.port, s.tls) for s in build_server_specs(cfg)}


def test_defaults_serve_client_api_only_on_https_7772():
    cfg = Settings()
    assert cfg.tls_enabled is True
    ports = _ports(cfg)
    assert ("app.client_app:app", 7772, True) in ports
    assert not any(app == "app.client_app:app" and not tls for app, _, tls in ports)
    assert all(port != 7771 for _, port, _ in ports)
    assert ("app.main:app", 7776, True) in ports
    assert ("app.main:app", 7777, False) in ports


def test_legacy_http_is_managed_by_the_runtime_switch_not_the_static_listeners():
    ports = _ports(Settings(client_api_http_enabled=True))
    assert all(port != 7771 for _, port, _ in ports)
    assert ("app.client_app:app", 7772, True) in ports


def test_legacy_http_enabled_from_env_or_database():
    from app.serve import legacy_http_wanted
    assert legacy_http_wanted(Settings(client_api_http_enabled=True), db_flag=False) is True
    assert legacy_http_wanted(Settings(client_api_http_enabled=False), db_flag=True) is True
    assert legacy_http_wanted(Settings(client_api_http_enabled=False), db_flag=False) is False


def test_no_client_api_listener_is_rejected():
    with pytest.raises(RuntimeError):
        build_server_specs(Settings(tls_enabled=False, client_api_http_enabled=False))


def test_http_only_install_still_allowed_when_legacy_api_is_forced_by_env():
    specs = build_server_specs(Settings(tls_enabled=False, client_api_http_enabled=True))
    assert all(s.app == "app.main:app" for s in specs)


def test_sans_include_endpoint_and_extras():
    cfg = Settings(server_endpoint="vpn.acme.com", tls_extra_sans="10.0.0.1, netloom.lan,")
    assert tls_sans(cfg) == ["vpn.acme.com", "10.0.0.1", "netloom.lan"]
