"""Outgoing email over SMTP (optional; invitations use it when it is configured).

The password is stored encrypted (secret_box.SMTP). Every failure is raised as MailError with a
readable message: callers show it and carry on, mail never blocks what triggered it.
"""
from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from email.utils import make_msgid

from app.models.server_config import ServerConfig
from app.utils import secret_box

TIMEOUT = 10  # seconds: an unreachable server must not hang the admin's request for long
TLS_MODES = ("starttls", "tls", "none")


class MailError(Exception):
    pass


def configured(cfg: ServerConfig | None) -> bool:
    return bool(cfg and cfg.smtp_host and cfg.smtp_from)


def _header(value: str) -> str:
    return " ".join(str(value).split())  # no CR/LF: header injection is impossible


def send(cfg: ServerConfig, to: str, subject: str, text: str, html: str | None = None) -> None:
    if not configured(cfg):
        raise MailError("El envío de emails no está configurado")
    msg = EmailMessage()
    msg["From"] = _header(cfg.smtp_from)
    msg["To"] = _header(to)
    msg["Subject"] = _header(subject)
    msg["Message-ID"] = make_msgid(domain=(cfg.smtp_from.rsplit("@", 1)[-1].strip("> ") or None))
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    mode = cfg.smtp_tls if cfg.smtp_tls in TLS_MODES else "starttls"
    port = cfg.smtp_port or (465 if mode == "tls" else 587)
    try:
        password = secret_box.decrypt(cfg.smtp_password, secret_box.SMTP) if cfg.smtp_username else None
        context = ssl.create_default_context()
        if mode == "tls":
            server = smtplib.SMTP_SSL(cfg.smtp_host, port, timeout=TIMEOUT, context=context)
        else:
            server = smtplib.SMTP(cfg.smtp_host, port, timeout=TIMEOUT)
        with server:
            if mode == "starttls":
                server.starttls(context=context)
            if cfg.smtp_username:
                server.login(cfg.smtp_username, password or "")
            server.send_message(msg)
    except secret_box.SecretUnavailable as e:
        raise MailError(f"No se pudo leer la contraseña SMTP guardada: {e}") from e
    except smtplib.SMTPAuthenticationError as e:
        raise MailError(f"El servidor SMTP rechazó el usuario o la contraseña ({e.smtp_code})") from e
    except smtplib.SMTPException as e:
        raise MailError(f"Error SMTP: {e}"[:300]) from e
    except (OSError, ValueError) as e:  # connection refused, DNS, timeout, TLS, bad header
        raise MailError(f"No se pudo conectar a {cfg.smtp_host}:{port}: {e}"[:300]) from e
