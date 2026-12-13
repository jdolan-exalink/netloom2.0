"""OPNsense driver (WireGuard in core, 24.x+).

Over SSH it runs a PHP script with OPNsense's own MVC models (the same ones the
web UI and REST API use), so the change is validated and stored in config.xml
like a GUI edit, then reloads WireGuard with configctl. OPNsense installs the
routes for the peer's allowed IPs itself, so syncing allowed IPs syncs routes.
"""
from __future__ import annotations

import base64
import json
import re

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

/* --- config.xml helpers (SimpleXML, no MVC model behind <nat> / <interfaces>) --- */

function nl_child($node, $name) {
    foreach ($node->children() as $child) {
        if ($child->getName() === $name) { return $child; }
    }
    return $node->addChild($name);
}

function nl_set($node, $name, $value) {
    foreach ($node->children() as $child) {
        if ($child->getName() === $name) { $child[0] = $value; return; }
    }
    $node->addChild($name, $value);
}

function nl_text($node, $name) {
    foreach ($node->children() as $child) {
        if ($child->getName() === $name) { return (string)$child; }
    }
    return '';
}

/**
 * Router mode only: assign the tunnel interface and masquerade the site's LAN into it.
 * The interface assignment is what OPNsense needs for the rule to resolve to a device,
 * and hybrid mode keeps the automatic WAN rules while adding this one.
 */
function netloom_outbound_nat($p) {
    $descr = substr('NetLoom ' . $p['instance'], 0, 32);
    $sources = $p['nat_sources'];

    /* The device is always wg{instance}, the number OPNsense gave this instance. */
    $device = null;
    $servers = new \OPNsense\Wireguard\Server();
    foreach ($servers->servers->server->iterateItems() as $node) {
        if ((string)$node->name === $p['instance']) { $device = 'wg' . (string)$node->instance; break; }
    }
    if ($device === null || $device === 'wg') {
        return ['applied' => false, 'reason' => 'sin número de instancia en OPNsense'];
    }

    /* pf refuses a ruleset that mentions a device which does not exist yet, so create it
       the same way OPNsense does on demand (wireguard_prepare). */
    $device_created = false;
    if (function_exists('exec')) {
        exec('/sbin/ifconfig ' . escapeshellarg($device) . ' >/dev/null 2>&1', $out, $rc);
        if ($rc !== 0) {
            exec('/sbin/ifconfig wg create name ' . escapeshellarg($device) . ' 2>/dev/null', $out, $rc);
            if ($rc !== 0) {
                return ['applied' => false, 'reason' => 'no se pudo crear el dispositivo ' . $device];
            }
            $device_created = true;
        }
        exec('/sbin/ifconfig ' . escapeshellarg($device) . ' group wireguard 2>/dev/null');
    }

    $cfg = Config::getInstance();
    $root = $cfg->object();

    /* Outbound NAT must be hybrid (or advanced) for manual rules to take effect. */
    $outbound = nl_child(nl_child($root, 'nat'), 'outbound');
    $mode = nl_text($outbound, 'mode');
    if ($mode === 'disabled') {
        return ['applied' => false, 'reason' => 'outbound NAT deshabilitado en OPNsense'];
    }
    if ($mode === '' || $mode === 'automatic') {
        nl_set($outbound, 'mode', 'hybrid');
        $mode = 'hybrid';
    }

    /* Interfaces > Assignments: reuse ours by device or description, else add one. */
    $interfaces = nl_child($root, 'interfaces');
    $ifkey = null;
    $created = false;
    foreach ($interfaces->children() as $node) {
        if (nl_text($node, 'if') === $device) { $ifkey = $node->getName(); break; }
        if ($ifkey === null && nl_text($node, 'descr') === $descr) { $ifkey = $node->getName(); }
    }
    if ($ifkey === null) {
        $max = 0;
        foreach ($interfaces->children() as $node) {
            if (preg_match('/^opt(\d+)$/', $node->getName(), $m)) { $max = max($max, (int)$m[1]); }
        }
        $ifkey = 'opt' . ($max + 1);
        $interfaces->addChild($ifkey);
        $created = true;
    }
    $iface = nl_child($interfaces, $ifkey);
    nl_set($iface, 'enable', '1');
    nl_set($iface, 'if', $device);
    nl_set($iface, 'descr', $descr);

    /* One rule per instance, updated in place when the script runs twice. */
    $rule = null;
    foreach ($outbound->children() as $child) {
        if ($child->getName() === 'rule' && nl_text($child, 'descr') === $descr) { $rule = $child; break; }
    }
    if ($rule === null) { $rule = $outbound->addChild('rule'); }
    nl_set($rule, 'interface', $ifkey);
    nl_set($rule, 'ipprotocol', 'inet');
    nl_set($rule, 'descr', $descr);
    /* Empty target means "translate to the interface address" (masquerade). */
    nl_set(nl_child($rule, 'source'), 'address', implode(',', $sources));

    $cfg->save();
    return ['applied' => true, 'interface' => $ifkey, 'device' => $device, 'mode' => $mode,
            'created_interface' => $created, 'created_device' => $device_created];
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
// Dedup: an older deploy (or a manual edit) can leave extra peers with our name.
$dupes = [];
foreach ($clients->clients->client->iterateItems() as $uuid => $node) {
    if ($uuid !== $cuuid && (string)$node->name === $p['peer_name']) { $dupes[] = $uuid; }
}
if ($dupes && method_exists($clients->clients->client, 'delItem')) {
    foreach ($dupes as $uuid) { $clients->clients->client->delItem($uuid); }
}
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
//    Any previous instance with our name is dropped first, so repeating the
//    script never leaves two tunnels for the same site.
$servers = new \OPNsense\Wireguard\Server();
$container = $servers->servers->server;
$stale = [];
foreach ($container->iterateItems() as $uuid => $node) {
    if ((string)$node->name === $p['instance']) { $stale[] = $uuid; }
}
$canDelete = method_exists($container, 'delItem');
if ($stale && $canDelete) {
    foreach ($stale as $uuid) { $container->delItem($uuid); }
}
$srv = null;
if (!($stale && $canDelete)) {
    $found = find_by_name($container, $p['instance']);
    $srv = $found[1];
}
if ($srv === null) {
    $srv = $container->Add();
    $srv->setNodes(['enabled' => '1', 'name' => $p['instance'], 'privkey' => $p['instance_privkey'],
                    'pubkey' => $p['instance_pubkey'], 'tunneladdress' => $p['address']]);
}
// Drop references to peers that no longer exist so the list never grows stale.
$known = [];
foreach ($clients->clients->client->iterateItems() as $uuid => $node) { $known[] = $uuid; }
$peers = array_values(array_filter(explode(',', (string)$srv->peers), function ($u) use ($known) {
    return $u !== '' && in_array($u, $known, true);
}));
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

// 4) Router mode only: the site's LAN is masqueraded into the tunnel.
$nat = ['applied' => false, 'mode' => $p['mode'] ?? 'roadwarrior'];
if (($p['mode'] ?? 'roadwarrior') === 'router' && !empty($p['nat_sources'])) {
    $nat = netloom_outbound_nat($p);
}
out(['state' => snapshot($p), 'changed' => true, 'nat' => $nat]);
"""


def build_script(
    d: DesiredTunnel,
    action: str,
    create: bool = False,
    mode: str = "router",
    nat_sources: list[str] | None = None,
) -> str:
    """The PHP program the router runs. `mode` is what separates a site (router, with the
    LAN masqueraded into the tunnel) from a roadwarrior client (tunnel and routes only)."""
    payload = {
        "action": action,
        "create": create,
        "mode": mode,
        "nat_sources": list(nat_sources or []) if mode == "router" else [],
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


def build_shell_command(script: str, name: str) -> str:
    """Wrap the program in something pasteable: the router runs /bin/sh, not PHP.

    It also applies the result — writing config.xml alone leaves the tunnel and the
    firewall ruleset untouched until something reloads them.
    """
    label = " ".join(str(name).split()) or "site"
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", label).strip("-").lower() or "site"
    path = f"/tmp/netloom-{slug}.php"
    return (
        "#!/bin/sh\n"
        f"# NetLoom · configuración OPNsense de {label}\n"
        "# Pegá este bloque completo en Diagnostics › Command Prompt (o en la SSH del router).\n"
        "set -e\n"
        f"cat > {path} <<'NETLOOM_EOF'\n"
        f"{script.rstrip()}\n"
        "NETLOOM_EOF\n"
        f"{PHP} {path}\n"
        "configctl wireguard configure\n"
        "configctl filter reload\n"
    )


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
        # Router mode also writes an interface assignment and an outbound NAT rule:
        # neither reaches pf until the firewall is reloaded.
        res = self.t.run("configctl filter reload", timeout=60)
        if res.exit_code != 0:
            raise RouterError("WireGuard quedó configurado pero el firewall no se recargó: "
                              + (res.stdout + res.stderr).strip()[:300])
        return self.preview(d, create), self.inspect(d, state)
