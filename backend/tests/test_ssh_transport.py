"""ParamikoTransport against a tiny in-process SSH server: exec, stdin, pinning."""
import socket
import threading
import time

import paramiko
import pytest

from app.services.routers.ssh_transport import ParamikoTransport, RouterError, fingerprint



class _Server(paramiko.ServerInterface):
    def __init__(self):
        self.commands = []
        self.event = threading.Event()

    def check_auth_password(self, username, password):
        return paramiko.AUTH_SUCCESSFUL if (username, password) == ("admin", "pw") else paramiko.AUTH_FAILED

    def get_allowed_auths(self, username):
        return "password"

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_exec_request(self, channel, command):
        command = command.decode()
        self.commands.append(command)

        def answer():
            time.sleep(0.1)  # let paramiko confirm the exec request first
            if command == "cat":
                data = b""
                while True:
                    chunk = channel.recv(1024)
                    if not chunk:
                        break
                    data += chunk
                channel.sendall(data)
            else:
                channel.sendall(f"ran {command}\n".encode())
                channel.sendall_stderr(b"warn\n")
            channel.send_exit_status(3 if command == "fail" else 0)
            channel.close()

        threading.Thread(target=answer, daemon=True).start()
        return True


@pytest.fixture
def ssh_server():
    key = paramiko.RSAKey.generate(2048)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    port = listener.getsockname()[1]
    stop = threading.Event()

    def serve():
        while not stop.is_set():
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            t = paramiko.Transport(conn)
            t.add_server_key(key)
            t.start_server(server=_Server())

    threading.Thread(target=serve, daemon=True).start()
    yield port, fingerprint(key.asbytes())
    stop.set()
    listener.close()


def test_exec_stdin_exit_code_and_fingerprint(ssh_server):
    port, fp = ssh_server
    t = ParamikoTransport("127.0.0.1", port, "admin", "password", "pw", None)
    try:
        assert t.host_key_fingerprint == fp
        res = t.run("/system resource print")
        assert res.stdout == "ran /system resource print\n" and res.stderr == "warn\n" and res.exit_code == 0
        assert t.run("cat", stdin="<?php echo 1;").stdout == "<?php echo 1;"
        assert t.run("fail").exit_code == 3
    finally:
        t.close()


def test_pinned_key_mismatch_sends_no_credentials(ssh_server):
    port, _ = ssh_server
    with pytest.raises(RouterError) as exc:
        ParamikoTransport("127.0.0.1", port, "admin", "password", "pw", "SHA256:otherkey")
    assert exc.value.status == "host_key_mismatch"


def test_wrong_password_and_unreachable(ssh_server):
    port, fp = ssh_server
    with pytest.raises(RouterError) as exc:
        ParamikoTransport("127.0.0.1", port, "admin", "password", "nope", fp)
    assert exc.value.status == "auth_failed"
    with pytest.raises(RouterError) as exc:
        ParamikoTransport("127.0.0.1", 1, "admin", "password", "pw", None, timeout=2)
    assert exc.value.status == "unreachable"
