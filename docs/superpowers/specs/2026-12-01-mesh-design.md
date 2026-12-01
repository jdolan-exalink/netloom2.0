# NetLoom 2.0 — Modo mesh (MVP)

Estado: aprobado por Juan ("dale vamos con el mesh") · 2026-12-01

## Objetivo

Que dos equipos autorizados a hablarse se conecten **directo** (WireGuard P2P) en vez de pasar por el servidor, y que si no pueden (NAT simétrico, UDP bloqueado, redes aisladas) el tráfico **siga pasando por el hub** sin cortarse. El servidor coordina; nunca ve el tráfico directo.

## Decisiones

| Tema | Decisión | Por qué |
|---|---|---|
| Coordinación | En el servidor actual, por la API de clientes (HTTPS 7772) | No hay servicio nuevo que desplegar |
| Descubrimiento de endpoints | El endpoint público que el hub ve en `wg show` (como un STUN) + endpoints locales que reporta el agente | Funciona detrás de NAT "cono" sin STUN propio |
| Relay | El hub WireGuard existente | Ya rutea 100.169.0.0/16; no hay que escribir un relay |
| Fallback | El agente agrega el peer directo con AllowedIPs `/32`; si no hay handshake en 20 s lo quita y el tráfico vuelve al hub; reintenta con backoff | WireGuard siempre prefiere la ruta más específica, así que hay que quitarla para volver al hub |
| Quién puede ir directo | El par A↔B solo si el firewall del hub lo dejaría pasar **en ambos sentidos** (`B ∈ compile(A)` y `A ∈ compile(B)`), o si el firewall está apagado | El mesh no puede abrir nada que el hub cierra |
| Interruptor | `mesh_enabled` global en Ajustes, apagado por defecto | Los clientes 1.x no lo conocen |
| Agente | Agente de referencia Linux en Python (`agent/`), contrato de API documentado para la app Windows/móvil | La app de Juan implementa el mismo contrato |

## API (cliente, HTTPS 7772, token del equipo)

- `POST /api/v1/client/mesh/candidates` `{listen_port, local_endpoints: ["192.168.1.20:51821"]}` → 204. Guarda candidatos del equipo.
- `GET /api/v1/client/mesh` → `{enabled, peers: [{peer_id, name, public_key, tunnel_ip, endpoints: ["ip:port", ...], persistent_keepalive}]}`. Solo pares autorizados, habilitados, con candidatos recientes (< 5 min). El primer endpoint es el observado por el hub.
- `POST /api/v1/client/mesh/status` `{direct: [peer_id], relayed: [peer_id]}` → 204. Lo usa el mapa.

Admin: `GET /api/topology` agrega `mesh: {enabled, links: [{a, b, state: "direct"|"relayed"}]}` (estado < 2 min).

## No incluido en el MVP

ICE completo, STUN/TURN propios, relay TLS/443, port mapping (UPnP/NAT-PMP), firewall local en el agente por puerto, apps móviles.

## Pruebas

- Unitarias: autorización de pares (firewall on/off, un solo sentido), candidatos vencidos, endpoints observados.
- Reales en 192.168.99.100: dos agentes en la misma red Docker → conexión **directa** (el hub no ve el tráfico); dos agentes en redes aisladas → **fallback** por el hub; el mapa muestra los enlaces.
