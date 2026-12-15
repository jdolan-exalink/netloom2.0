from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ClientSsoLogin(Base):
    """One SSO sign-in of the desktop app, brokered by the hub (docs/CLIENT_API.md, "Single sign-on").

    ``id`` travels in the browser link; ``secret_hash`` is the hash of the secret only the app
    holds, needed to collect the session. ``user_code_hash``: the short code the app shows, which
    the person types in the browser after signing in (whoever starts a login cannot hand someone
    a link and collect their session). ``confirm_hash``: the cookie of the browser that signed in.
    pending -> confirm -> authenticated -> consumed, or failed.
    """
    __tablename__ = "client_sso_logins"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    secret_hash: Mapped[str] = mapped_column(String, nullable=False)
    state: Mapped[str] = mapped_column(String, nullable=False)  # "c.<id>"
    nonce: Mapped[str] = mapped_column(String, nullable=False)
    verifier: Mapped[str] = mapped_column(String, nullable=False)  # PKCE
    public_key: Mapped[str | None] = mapped_column(String, nullable=True)
    os: Mapped[str | None] = mapped_column(String, nullable=True)
    start_ip: Mapped[str | None] = mapped_column(String, nullable=True)
    user_code_hash: Mapped[str] = mapped_column(String, nullable=False)
    confirm_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    status: Mapped[str] = mapped_column(String, nullable=False, default="pending")
    message: Mapped[str | None] = mapped_column(String, nullable=True)
    user_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
