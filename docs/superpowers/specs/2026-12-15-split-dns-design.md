# Split DNS por dominio y por grupo — diseño

## Por qué
Hoy el DNS interno del hub contesta los nombres de la VPN (`*.netloom`) y manda todo lo demás a los
DNS de salida. Una empresa con `corp.local` resuelto por su DNS interno (10.10.10.53 en Planta)
no tiene cómo hacer que los equipos lo usen solo para ese dominio. NetBird lo da gratis con
dominios por grupo; es el punto 3 de la comparativa (aprobado: "dale con todo", 2026-12-15).

## Qué ve el administrador
Gateways → DNS interno → **Reenvíos por dominio**: una lista de reglas
`dominio → servidores DNS [→ grupos]`. Ejemplo: `corp.local → 10.10.10.53, 10.10.10.54`, solo
para el grupo "Soporte". Sin grupos = toda la organización. Se pueden pausar y borrar.

## Reglas
- El hub ya es el DNS de los equipos (`DNS = <hub>, <dominio>`) cuando el DNS interno está
  prendido. Una consulta por `x.corp.local` (o `corp.local`) de un equipo que está en uno de los
  grupos de la regla va a los servidores de la regla; si no está, sigue a los DNS de salida como
  hasta ahora. Gana el dominio más largo que coincida.
- El equipo se reconoce por la IP de origen (su IP de túnel); la pertenencia es la misma que usa
  el compilador de políticas (`membership.effective_groups`: grupos del equipo + de su dueño).
- Multitenancy: cada listener usa las reglas de su organización (wg0 = Default; cada red VPN
  extra, la de su dueño).
- El dominio no puede ser el dominio de la VPN ni estar dentro de él; servidores = 1 a 3 IP.
- Si los servidores no contestan → SERVFAIL (no se cae a los DNS públicos: no filtrar nombres
  internos afuera).
- Requiere el DNS interno prendido; el panel lo avisa. Los equipos con DNS propio (`peer.dns`) no
  usan el hub y no reciben reenvíos.
- El hub llega a esos servidores por las rutas que ya tiene (la red del sitio); el sitio tiene
  que poder contestarle a la IP del hub (en la VPN ya es así).
- `GET /api/v1/client/config` agrega `dns_routes: [{domain, servers}]` con las reglas que le
  tocan al equipo, para que las apps puedan hacer split DNS nativo más adelante.

## Cómo
- Tabla `dns_forwards` (id, org_id, domain, servers CSV, group_ids JSON, enabled, created_at).
- `Zone` suma `forwards: tuple[Forward(domain, servers, peer_ips | None)]` armado en
  `build_zone`/`build_overlay_zone` (se refresca cada 10 s con la zona).
- `DnsServer.handle` pasa la IP de origen: `answer()` → si None, `dns_service.forward_for(zone,
  qname, src_ip)` → reenvía a esos servidores o a los de salida.
- API `GET/POST /api/dns/forwards`, `PATCH/DELETE /api/dns/forwards/{id}` (admin, por organización).

## Fuera de alcance
Split DNS nativo en las apps (NRPT/resolved) — queda el dato en /config. DNS sobre TLS.

## Enfoques descartados
- Solo mandar los dominios a las apps (NetBird): necesita apps nuevas en todas las plataformas;
  el reenvío en el hub funciona ya con cualquier WireGuard.
- Por red en vez de por grupo: el pedido de la comparativa es por grupo.
