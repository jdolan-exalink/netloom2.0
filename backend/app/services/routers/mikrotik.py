"""MikroTik RouterOS (v7) driver: reads the live WireGuard state over SSH and applies
only the differences (interface, address, server peer, routes tagged netloom-<id>)."""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field

from app.services.routers.desired import DesiredTunnel, Inspection, normalize_cidrs
from app.services.routers.ssh_transport import RouterError, Transport

_PAIR_RE = re.compile(r'([A-Za-z0-9.\-]+)=("(?:[^"\\]|\\.)*"|\S*)')
_ERROR_RE = re.compile(
    r"(failure:|syntax error|expected end of command|bad command name|no such item|"
    r"input does not match|invalid value|ambiguous value|not enough permissions|already have)",
    re.IGNORECASE,
)


def parse_terse(output: str) -> list[dict[str, str]]:
    """Parse `print terse` output: one item per line, key=value pairs, flags before them."""
    items = []
    for line in output.splitlines():
        if "=" not in line:
            continue
        first = _PAIR_RE.search(line)
        prefix = line[: first.start()] if first else ""
        item = {k: (v[1:-1].replace('\\"', '"') if v.startswith('"') else v) for k, v in _PAIR_RE.findall(line)}
        # Flags (X = disabled, I = invalid, D = dynamic...) sit between the index and the first pair.
        item["_flags"] = "".join(ch for ch in prefix if ch.isalpha())
        items.append(item)
    return items


def _cidr_set(csv: str) -> set[str]:
    return set(normalize_cidrs(p for p in csv.split(",") if p.strip()))


@dataclass
class MikroTikState:
    interface: dict | None
    addresses: list[str]
    server_peer: dict | None
    marked_routes: list[dict]
    gateway_routes: list[dict]
    lan_list_exists: bool
    in_lan_list: bool
    raw: dict = field(default_factory=dict)


class MikroTikDriver:
    vendor = "mikrotik"

    def __init__(self, transport: Transport):
        self.t = transport

    # -- reading -------------------------------------------------------------
    def _query(self, command: str) -> list[dict[str, str]]:
        res = self.t.run(command, timeout=30)
        text = res.stdout + res.stderr
        if _ERROR_RE.search(text):
            raise RouterError(f"RouterOS respondió con un error a «{command}»: {text.strip()[:300]}")
        return parse_terse(res.stdout)

    def identify(self) -> str:
        res = self.t.run("/system resource print", timeout=20)
        m = re.search(r"version:\s*(\S+)", res.stdout)
        board = re.search(r"board-name:\s*(.+)", res.stdout)
        if not m:
            raise RouterError("El equipo no respondió como un MikroTik RouterOS (no se encontró la versión)")
        version = m.group(1)
        if version.split(".")[0].isdigit() and int(version.split(".")[0]) < 7:
            raise RouterError(f"RouterOS {version} no tiene WireGuard; se necesita RouterOS 7 o superior")
        return f"RouterOS {version}" + (f" · {board.group(1).strip()}" if board else "")

    def read_state(self, d: DesiredTunnel) -> MikroTikState:
        iface = next(iter(self._query(f'/interface wireguard print terse where name="{d.interface}"')), None)
        addresses, server_peer, gw_routes, lan_exists, in_lan = [], None, [], False, False
        if iface:
            addresses = [a.get("address", "") for a in self._query(f'/ip address print terse where interface="{d.interface}"')]
            peers = self._query(f'/interface wireguard peers print terse where interface="{d.interface}"')
            server_peer = next((p for p in peers if p.get("public-key") == d.server_public_key), None)
            gw_routes = self._query(f'/ip route print terse where gateway="{d.interface}"')
            lan_exists = bool(self._query('/interface list print terse where name="LAN"'))
            if lan_exists:
                in_lan = bool(self._query(f'/interface list member print terse where list="LAN" interface="{d.interface}"'))
        marked = self._query(f'/ip route print terse where comment="{d.marker}"')
        return MikroTikState(iface, addresses, server_peer, marked, gw_routes, lan_exists, in_lan)

    # -- comparing -------------------------------------------------------------
    def inspect(self, d: DesiredTunnel, s: MikroTikState | None = None) -> Inspection:
        s = s or self.read_state(d)
        if not s.interface:
            return Inspection(False, [f"No existe la interfaz WireGuard «{d.interface}» en el router"],
                              missing_routes=list(d.routes))
        diffs: list[str] = []
        notes: list[str] = []
        if s.interface.get("public-key") and s.interface["public-key"] != d.public_key:
            diffs.append(f"La interfaz «{d.interface}» usa otra clave privada (no es la de este sitio)")
        if "X" in s.interface.get("_flags", "") or s.interface.get("disabled") == "yes":
            diffs.append(f"La interfaz «{d.interface}» está deshabilitada")
        if not any(_same_ip(a, d.address) for a in s.addresses):
            diffs.append(f"Falta la dirección del túnel {d.address}")
        if not s.server_peer:
            diffs.append("Falta el peer del servidor NetLoom en la interfaz")
        else:
            current = _cidr_set(s.server_peer.get("allowed-address", ""))
            wanted = set(d.allowed_ips)
            if current != wanted:
                add, rem = sorted(wanted - current), sorted(current - wanted)
                diffs.append("Redes permitidas desactualizadas" + (f"; faltan {', '.join(add)}" if add else "")
                             + (f"; sobran {', '.join(rem)}" if rem else ""))
            if s.server_peer.get("endpoint-address") != d.endpoint_host or str(s.server_peer.get("endpoint-port")) != str(d.endpoint_port):
                diffs.append(f"El endpoint del servidor no es {d.endpoint_host}:{d.endpoint_port}")
            if "X" in s.server_peer.get("_flags", "") or s.server_peer.get("disabled") == "yes":
                diffs.append("El peer del servidor está deshabilitado")
        have = self._route_dsts(s)
        missing = [r for r in d.routes if r not in have]
        extra = sorted({_norm(r.get("dst-address", "")) for r in s.marked_routes} - set(d.routes) - {""})
        if missing:
            diffs.append(f"Faltan rutas: {', '.join(missing)}")
        if extra:
            diffs.append(f"Rutas que ya no corresponden: {', '.join(extra)}")
        unmarked = sorted(r for r in d.routes if r in self._unmarked_dsts(s, d))
        if unmarked:
            notes.append(f"Rutas creadas a mano hacia {d.interface} (sin etiqueta NetLoom): {', '.join(unmarked)}. Se respetan.")
        if s.lan_list_exists and not s.in_lan_list:
            notes.append(f"La interfaz «{d.interface}» no está en la lista LAN: el firewall por defecto puede bloquear el tráfico que llega del túnel.")
        return Inspection(True, diffs, missing, extra, notes)

    @staticmethod
    def _route_dsts(s: MikroTikState) -> set[str]:
        return {_norm(r.get("dst-address", "")) for r in s.marked_routes + s.gateway_routes}

    @staticmethod
    def _unmarked_dsts(s: MikroTikState, d: DesiredTunnel) -> set[str]:
        return {_norm(r.get("dst-address", "")) for r in s.gateway_routes if r.get("comment") != d.marker}

    # -- planning --------------------------------------------------------------
    def plan(self, d: DesiredTunnel, s: MikroTikState, create: bool) -> list[str]:
        """Commands that bring the router to the desired state. Pure: no I/O.

        Every object this plan is about to create is removed first (scoped to the
        NetLoom marker), so re-running a deploy never leaves duplicates behind
        even when the state read missed a stale entry.
        """
        q = lambda v: f'"{v}"'  # noqa: E731 - values are validated in DesiredTunnel.validate
        cmds: list[str] = []
        allowed = ",".join(d.allowed_ips)
        if not s.interface:
            if not create:
                raise RouterError(f"El túnel no está desplegado (no existe «{d.interface}»). Usá «Desplegar».", status="not_deployed")
            cmds.append(f"/interface wireguard add name={q(d.interface)} private-key={q(d.private_key)} comment={q(d.marker)}")
        else:
            if s.interface.get("public-key") and s.interface["public-key"] != d.public_key:
                raise RouterError(
                    f"Ya existe una interfaz «{d.interface}» con otra clave; NetLoom no la modifica. "
                    "Elegí otro nombre de interfaz o borrala en el router.", status="conflict")
            if create and ("X" in s.interface.get("_flags", "") or s.interface.get("disabled") == "yes"):
                cmds.append(f"/interface wireguard enable [find name={q(d.interface)}]")
        if not any(_same_ip(a, d.address) for a in s.addresses):
            cmds.append(f"/ip address remove [find interface={q(d.interface)} comment={q(d.marker)}]")
            cmds.append(f"/ip address add address={d.address} interface={q(d.interface)} comment={q(d.marker)}")
        psk = f" preshared-key={q(d.preshared_key)}" if d.preshared_key else ""
        if not s.server_peer:
            cmds.append(f"/interface wireguard peers remove [find interface={q(d.interface)} comment={q(d.marker)}]")
            cmds.append(
                f"/interface wireguard peers add interface={q(d.interface)} public-key={q(d.server_public_key)}"
                f" endpoint-address={d.endpoint_host} endpoint-port={d.endpoint_port} allowed-address={allowed}"
                f" persistent-keepalive={d.keepalive}s{psk} comment={q(d.marker)}")
        else:
            sel = f"[find interface={q(d.interface)} public-key={q(d.server_public_key)}]"
            changes = []
            if _cidr_set(s.server_peer.get("allowed-address", "")) != set(d.allowed_ips):
                changes.append(f"allowed-address={allowed}")
            if s.server_peer.get("endpoint-address") != d.endpoint_host:
                changes.append(f"endpoint-address={d.endpoint_host}")
            if str(s.server_peer.get("endpoint-port")) != str(d.endpoint_port):
                changes.append(f"endpoint-port={d.endpoint_port}")
            if changes:
                cmds.append(f"/interface wireguard peers set {sel} {' '.join(changes)}")
            if create and ("X" in s.server_peer.get("_flags", "") or s.server_peer.get("disabled") == "yes"):
                cmds.append(f"/interface wireguard peers enable {sel}")
        wanted = set(d.routes)
        for r in s.marked_routes:
            dst = _norm(r.get("dst-address", ""))
            if dst and dst not in wanted:
                cmds.append(f"/ip route remove [find comment={q(d.marker)} dst-address={dst}]")
        have = self._route_dsts(s)
        for dst in d.routes:
            if dst not in have:
                cmds.append(f"/ip route remove [find comment={q(d.marker)} dst-address={dst}]")
                cmds.append(f"/ip route add dst-address={dst} gateway={q(d.interface)} comment={q(d.marker)}")
        if create and not s.in_lan_list:
            cmds.append(
                f':if ([:len [/interface list find name="LAN"]] > 0 && '
                f'[:len [/interface list member find list="LAN" interface={q(d.interface)}]] = 0) do={{'
                f'/interface list member add list=LAN interface={q(d.interface)} comment={q(d.marker)}}}')
        return cmds

    # -- applying --------------------------------------------------------------
    def apply(self, d: DesiredTunnel, create: bool) -> tuple[list[str], Inspection]:
        state = self.read_state(d)
        cmds = self.plan(d, state, create)
        for cmd in cmds:
            res = self.t.run(cmd, timeout=30)
            text = (res.stdout + res.stderr).strip()
            if res.exit_code != 0 or _ERROR_RE.search(text):
                raise RouterError(f"RouterOS rechazó «{redact(cmd)}»: {text[:300] or f'código {res.exit_code}'}")
        return cmds, self.inspect(d)


def redact(cmd: str) -> str:
    return re.sub(r'(private-key|preshared-key)="[^"]*"', r'\1="••••"', cmd)


def _norm(cidr: str) -> str:
    try:
        return str(ipaddress.ip_network(cidr, strict=False))
    except ValueError:
        return cidr


def _same_ip(a: str, b: str) -> bool:
    try:
        return ipaddress.ip_interface(a).ip == ipaddress.ip_interface(b).ip
    except ValueError:
        return False
