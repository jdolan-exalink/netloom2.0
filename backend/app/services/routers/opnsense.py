"""OPNsense driver (WireGuard in core, 24.x+).

Over SSH it runs a PHP script with OPNsense's own MVC models (the same ones the
web UI and REST API use), so the change is validated and stored in config.xml
like a GUI edit, then reloads WireGuard with configctl. OPNsense installs the
routes for the peer's allowed IPs itself, so syncing allowed IPs syncs routes.
"""
from __future__ import annotations

import base64
import json

from app.services.routers.desired import DesiredTunnel, Inspection, normalize_cidrs
from app.services.routers.ssh_transport import RouterError, Transport

PHP = "/usr/local/bin/php"
PEER_NAME = "netloom_hub"
JSON_MARK = "NETLOOM_JSON:"

# Payload is base64-encoded JSON: no operator value is ever interpolated as code.
PHP_SCRIPT = r"""<?php
require_once('script/load_phalcon.php');
use OPNsense\Core\Config;

function out($d) { echo "\n" . 'NETLOOM_JSON:' . json_encode($d) . "\n"; exit(0); }
function find_by_name($arr, $name) {
    foreach ($arr->iterateItems() as $uuid => $node) {
        if ((string)$node->name === $name) { return [$uuid, $node]; }
    }
    return [null, null];
}
function validation_errors($mdl) {
    $errs = [];
    foreach ($mdl->performValidation() as $msg) { $errs[] = $msg->getField() . ': ' . $msg->getMessage(); }
    return $errs;
}
function snapshot($p) {
    $general = new \OPNsense\Wireguard\General();
    $servers = new \OPNsense\Wireguard\Server();
    $clients = new \OPNsense\Wireguard\Client();
    list($suuid, $srv) = find_by_name($servers->servers->server, $p['instance']);
    list($cuuid, $cli) = find_by_name($clients->clients->client, $p['peer_name']);
    return [
        'enabled' => (string)$general->enabled,
        'instance' => $srv === null ? null : [
            'uuid' => $suuid, 'enabled' => (string)$srv->enabled, 'pubkey' => (string)$srv->pubkey,
            'tunneladdress' => (string)$srv->tunneladdress, 'peers' => (string)$srv->peers,
            'disableroutes' => (string)$srv->disableroutes],
        'peer' => $cli === null ? null : [
            'uuid' => $cuuid, 'enabled' => (string)$cli->enabled, 'pubkey' => (string)$cli->pubkey,
            'tunneladdress' => (string)$cli->tunneladdress, 'serveraddress' => (string)$cli->serveraddress,
            'serverport' => (string)$cli->serverport],
    ];
}

$p = json_decode(base64_decode('%PAYLOAD%'), true);
try {
    $state = snapshot($p);
} catch (\Throwable $e) {
    out(['error' => 'wireguard_missing', 'message' => $e->getMessage()]);
}
if ($p['action'] === 'read') { out(['state' => $state]); }
if ($state['instance'] === null && !$p['create']) { out(['error' => 'not_deployed']); }
if ($state['instance'] !== null && $state['instance']['pubkey'] !== $p['instance_pubkey']) { out(['error' => 'key_conflict']); }

// 1) Peer (the NetLoom hub). Saved first: the instance references it by uuid.
$clients = new \OPNsense\Wireguard\Client();
list($cuuid, $cli) = find_by_name($clients->clients->client, $p['peer_name']);
if ($cli === null) { $cli = $clients->clients->client->Add(); $cuuid = $cli->getAttributes()['uuid']; }
$cli->setNodes([
    'enabled' => '1', 'name' => $p['peer_name'], 'pubkey' => $p['server_pubkey'], 'psk' => $p['psk'],
    'tunneladdress' => implode(',', $p['allowed']), 'serveraddress' => $p['endpoint'],
    'serverport' => (string)$p['endpoint_port'], 'keepalive' => (string)$p['keepalive'],
]);
$errs = validation_errors($clients);
if ($errs) { out(['error' => 'validation', 'message' => implode('; ', $errs)]); }
$clients->serializeToConfig();
Config::getInstance()->save();

// 2) Instance (the local tunnel of this site).
$servers = new \OPNsense\Wireguard\Server();
list($suuid, $srv) = find_by_name($servers->servers->server, $p['instance']);
if ($srv === null) {
    $srv = $servers->servers->server->Add();
    $srv->setNodes(['enabled' => '1', 'name' => $p['instance'], 'privkey' => $p['instance_privkey'],
                    'pubkey' => $p['instance_pubkey'], 'tunneladdress' => $p['address']]);
}
$peers = array_values(array_filter(explode(',', (string)$srv->peers)));
if (!in_array($cuuid, $peers, true)) { $peers[] = $cuuid; }
$srv->peers->setValue(implode(',', $peers));
if ($p['create']) { $srv->enabled->setValue('1'); }
$errs = validation_errors($servers);
if ($errs) { out(['error' => 'validation', 'message' => implode('; ', $errs)]); }
$servers->serializeToConfig();
Config::getInstance()->save();

// 3) WireGuard service on.
if ($p['create']) {
    $general = new \OPNsense\Wireguard\General();
    $general->enabled->setValue('1');
    $general->serializeToConfig();
    Config::getInstance()->save();
}
out(['state' => snapshot($p), 'changed' => true]);
"""


def build_script(d: DesiredTunnel, action: str, create: bool = False) -> str:
    payload = {
        "action": action,
        "create": create,
        "instance": d.interface,
        "peer_name": PEER_NAME,
        "instance_privkey": d.private_key,
        "instance_pubkey": d.public_key,
        "address": d.address,
        "server_pubkey": d.server_public_key,
        "psk": d.preshared_key or "",
        "endpoint": d.endpoint_host,
        "endpoint_port": d.endpoint_port,
        "keepalive": d.keepalive,
        "allowed": d.routes,
    }
    encoded = base64.b64encode(json.dumps(payload).encode()).decode()
    return PHP_SCRIPT.replace("%PAYLOAD%", encoded)


def parse_output(stdout: str) -> dict:
    for line in reversed(stdout.splitlines()):
        if line.startswith(JSON_MARK):
            return json.loads(line[len(JSON_MARK):])
    raise RouterError("OPNsense no devolvió una respuesta reconocible: " + (stdout.strip()[-300:] or "(vacía)"))


class OPNsenseDriver:
    vendor = "opnsense"

    def __init__(self, transport: Transport):
        self.t = transport

    def identify(self) -> str:
        res = self.t.run("opnsense-version", timeout=20)
        text = res.stdout.strip()
        if res.exit_code != 0 or not text.lower().startswith("opnsense"):
            raise RouterError("El equipo no respondió como OPNsense (falta opnsense-version). "
                              "Usá un usuario con shell (root o uno con /bin/sh).")
        return text.splitlines()[0]

    def _run_php(self, d: DesiredTunnel, action: str, create: bool = False) -> dict:
        res = self.t.run(PHP, stdin=build_script(d, action, create), timeout=90)
        data = parse_output(res.stdout + "\n" + res.stderr)
        err = data.get("error")
        if err == "wireguard_missing":
            raise RouterError("WireGuard no está disponible en este OPNsense (se necesita 24.1 o superior). "
                              + data.get("message", ""))
        if err == "not_deployed":
            raise RouterError(f"El túnel no está desplegado (no existe la instancia «{d.interface}»). Usá «Desplegar».",
                              status="not_deployed")
        if err == "key_conflict":
            raise RouterError(f"Ya existe una instancia «{d.interface}» con otra clave; NetLoom no la modifica. "
                              "Elegí otro nombre o borrala en OPNsense.", status="conflict")
        if err:
            raise RouterError(f"OPNsense rechazó la configuración: {data.get('message', err)}")
        return data["state"]

    def read_state(self, d: DesiredTunnel) -> dict:
        return self._run_php(d, "read")

    def inspect(self, d: DesiredTunnel, state: dict | None = None) -> Inspection:
        s = state if state is not None else self.read_state(d)
        inst, peer = s.get("instance"), s.get("peer")
        if not inst:
            return Inspection(False, [f"No existe la instancia WireGuard «{d.interface}» en OPNsense"],
                              missing_routes=list(d.routes))
        diffs, notes = [], []
        if inst.get("pubkey") != d.public_key:
            diffs.append(f"La instancia «{d.interface}» usa otra clave (no es la de este sitio)")
        if inst.get("enabled") != "1":
            diffs.append("La instancia está deshabilitada")
        if s.get("enabled") != "1":
            diffs.append("El servicio WireGuard de OPNsense está apagado")
        missing, extra = list(d.routes), []
        if not peer:
            diffs.append("Falta el peer del servidor NetLoom")
        else:
            if peer.get("uuid") not in (inst.get("peers") or "").split(","):
                diffs.append("El peer del servidor no está asociado a la instancia")
            current = set(normalize_cidrs(peer.get("tunneladdress", "").split(",")))
            wanted = set(d.routes)
            missing, extra = sorted(wanted - current), sorted(current - wanted)
            if missing:
                diffs.append(f"Faltan redes/rutas: {', '.join(missing)}")
            if extra:
                diffs.append(f"Redes que ya no corresponden: {', '.join(extra)}")
            if peer.get("serveraddress") != d.endpoint_host or str(peer.get("serverport")) != str(d.endpoint_port):
                diffs.append(f"El endpoint del servidor no es {d.endpoint_host}:{d.endpoint_port}")
            if peer.get("pubkey") != d.server_public_key:
                diffs.append("El peer «netloom_hub» tiene otra clave pública de servidor")
            if peer.get("enabled") != "1":
                diffs.append("El peer del servidor está deshabilitado")
        if inst.get("disableroutes") == "1":
            notes.append("La instancia tiene «Disable routes» activo: OPNsense no instalará las rutas.")
        notes.append("Recordá permitir el tráfico del túnel con una regla en Firewall › Reglas › WireGuard.")
        return Inspection(True, diffs, missing, extra, notes)

    def preview(self, d: DesiredTunnel, create: bool) -> list[str]:
        verb = "Crear o actualizar" if create else "Actualizar"
        lines = [f"{verb} peer «{PEER_NAME}»: clave del servidor, endpoint {d.endpoint_host}:{d.endpoint_port}, "
                 f"redes {', '.join(d.routes) or '(ninguna)'}"]
        if create:
            lines.append(f"Crear la instancia «{d.interface}» con dirección {d.address} si no existe, y habilitar WireGuard")
        lines.append("configctl wireguard configure")
        return lines

    def apply(self, d: DesiredTunnel, create: bool) -> tuple[list[str], Inspection]:
        before = self.read_state(d)
        if not before.get("instance") and not create:
            raise RouterError(f"El túnel no está desplegado (no existe la instancia «{d.interface}»). Usá «Desplegar».",
                              status="not_deployed")
        if self.inspect(d, before).in_sync:
            return [], self.inspect(d, before)
        state = self._run_php(d, "apply", create)
        res = self.t.run("configctl wireguard configure", timeout=60)
        if "action not found" in (res.stdout + res.stderr).lower():
            res = self.t.run("configctl wireguard restart", timeout=60)
        if res.exit_code != 0:
            raise RouterError(f"Configuración guardada pero WireGuard no se recargó: {(res.stdout + res.stderr).strip()[:300]}")
        return self.preview(d, create), self.inspect(d, state)
