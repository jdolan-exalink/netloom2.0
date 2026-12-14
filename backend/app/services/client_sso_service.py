"""SSO for the desktop app, brokered by the hub (docs/CLIENT_API.md, "Single sign-on").

The app starts a login and gets a browser link plus a secret. The browser goes through the
panel to the provider and back to the panel's registered callback, which marks the login
authenticated. The app collects the session with its secret, once.
"""
from __future__ import annotations

from app.models.server_config import ServerConfig
from app.services import oidc_service


def sso_available(cfg: ServerConfig | None) -> bool:
    """SSO is configured and the panel's callback is known (saved with the SSO settings)."""
    return bool(oidc_service.configured(cfg) and cfg.oidc_redirect_uri)
