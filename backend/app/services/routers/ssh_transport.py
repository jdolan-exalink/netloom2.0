"""SSH transport with host-key pinning (trust on first use).

The host key is verified before any credential is sent, so a router that
changes its key (or an impostor) never receives the password.
"""
from __future__ import annotations

import base64
import hashlib
import io
import socket
from dataclasses import dataclass
from typing import Protocol


class RouterError(RuntimeError):
    """Problem talking to a router; message is shown to the operator."""

    def __init__(self, message: str, status: str = "error"):
        super().__init__(message)
        self.status = status


@dataclass
class CommandResult:
    exit_code: int
    stdout: str
    stderr: str


class Transport(Protocol):
    host_key_fingerprint: str | None

    def run(self, command: str, stdin: str | None = None, timeout: float = 60) -> CommandResult: ...

    def close(self) -> None: ...


def fingerprint(key_bytes: bytes) -> str:
    """OpenSSH-style SHA256 fingerprint."""
    return "SHA256:" + base64.b64encode(hashlib.sha256(key_bytes).digest()).decode().rstrip("=")


def _load_private_key(text: str, paramiko):
    errors = []
    for cls_name in ("Ed25519Key", "ECDSAKey", "RSAKey"):
        cls = getattr(paramiko, cls_name, None)
        if cls is None:
            continue
        try:
            return cls.from_private_key(io.StringIO(text))
        except Exception as exc:  # noqa: BLE001 - try next key type
            errors.append(str(exc))
    raise RouterError("La clave privada SSH no es válida (se aceptan Ed25519, ECDSA o RSA sin passphrase)")


class ParamikoTransport:
    def __init__(self, host: str, port: int, username: str, auth_method: str, secret: str,
                 pinned_fingerprint: str | None, timeout: float = 10):
        try:
            import paramiko
        except ImportError as exc:  # pragma: no cover - dependency declared in requirements
            raise RouterError("Falta la librería paramiko en el servidor NetLoom") from exc
        self._paramiko = paramiko
        try:
            sock = socket.create_connection((host, port), timeout=timeout)
        except OSError as exc:
            raise RouterError(f"No se pudo conectar a {host}:{port} ({exc})", status="unreachable") from exc
        try:
            transport = paramiko.Transport(sock)
            transport.banner_timeout = timeout
            transport.start_client(timeout=timeout)
            key = transport.get_remote_server_key()
        except Exception as exc:
            sock.close()
            raise RouterError(f"Falló la negociación SSH con {host}:{port} ({exc})", status="unreachable") from exc
        self.host_key_fingerprint = fingerprint(key.asbytes())
        if pinned_fingerprint and pinned_fingerprint != self.host_key_fingerprint:
            transport.close()
            raise RouterError(
                f"La huella SSH del router cambió (esperada {pinned_fingerprint}, recibida "
                f"{self.host_key_fingerprint}). No se enviaron credenciales. Si el cambio es legítimo, "
                "olvidá la huella guardada y volvé a probar.",
                status="host_key_mismatch",
            )
        try:
            if auth_method == "key":
                transport.auth_publickey(username, _load_private_key(secret, paramiko))
            else:
                transport.auth_password(username, secret)
        except RouterError:
            transport.close()
            raise
        except Exception as exc:
            transport.close()
            raise RouterError(f"El router rechazó el usuario o la credencial ({exc})", status="auth_failed") from exc
        self._transport = transport

    def run(self, command: str, stdin: str | None = None, timeout: float = 60) -> CommandResult:
        chan = self._transport.open_session(timeout=10)
        chan.settimeout(timeout)
        try:
            chan.exec_command(command)
            if stdin is not None:
                chan.sendall(stdin.encode())
            chan.shutdown_write()
            # paramiko buffers stderr separately, so reading stdout to EOF first cannot deadlock.
            out = chan.makefile("rb").read()
            err = chan.makefile_stderr("rb").read()
            code = chan.recv_exit_status()
        except socket.timeout as exc:
            raise RouterError(f"El router no respondió a tiempo ejecutando: {command[:60]}") from exc
        finally:
            chan.close()
        return CommandResult(code, out.decode(errors="replace"), err.decode(errors="replace"))

    def close(self) -> None:
        self._transport.close()
