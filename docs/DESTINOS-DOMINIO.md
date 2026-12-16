# Destinos por dominio

Un recurso (Acceso → Recursos) puede tener, además de IP y subredes, **dominios**: un nombre
exacto (`intranet.empresa.com`) o un comodín (`*.empresa.local`). El hub resuelve los nombres
exactos y el acceso sigue a sus IP aunque cambien, sin tocar las reglas.

## Cargar un dominio
En el editor del recurso, **Dominio** en lugar de **IP o subred**. Mismos puertos, protocolo y
nombre opcional que una IP.

- Solo el nombre: sin `https://`, ruta, puerto ni `@`. Mayúsculas y el punto final se ignoran; los
  nombres con acentos se guardan en IDNA (`ñandú.com.ar` → `xn--and-6ma2c.com.ar`).
- Al menos dos niveles (`intranet` solo no). El comodín solo al principio y con al menos dos
  niveles detrás (`*.empresa.local` sí, `*.local` no).
- No puede estar dentro del dominio de la VPN (`*.netloom`): esos nombres ya los contesta el hub.

## Cómo se resuelve
- El hub **activo** (con PostgreSQL en HA, el líder) resuelve los nombres exactos en segundo plano
  (A y AAAA), con los mismos DNS a los que reenvía su DNS interno (Redes → DNS → DNS de salida, o
  los del sistema). Si una regla de **reenvío por dominio** de la organización cubre el nombre, usa
  los servidores de esa regla (así `intranet.corp.local` se resuelve con el DNS de la empresa).
- Respeta el TTL de la respuesta, entre **1 minuto y 1 hora** (5 minutos si no trae TTL).
- Guarda hasta **32 IP** por dominio y la hora de la última resolución.
- Si falla, guarda el error (se ve en el recurso) y reintenta al minuto. Las **últimas IP buenas se
  mantienen hasta 24 h**; después se quitan.
- Cuando cambia el conjunto de IP de un dominio se reaplican los permisos, como cualquier cambio:
  firewall del hub y configuración de los equipos.
- **Resolver ahora** (en el recurso) pide una resolución inmediata; se puede pedir una vez cada
  30 segundos por recurso. Nunca se resuelve dentro de un pedido al panel ni al compilar las
  reglas: el compilador solo usa las IP guardadas.

## Qué abre
- Cada IPv4 resuelta es un destino `/32` del recurso, con sus puertos: una regla grupo → recurso
  que permite la abre en el firewall del hub y una que bloquea la cierra, igual que una IP cargada
  a mano (postura por regla y organizaciones incluidas).
- Los equipos con acceso reciben esas `/32` en sus AllowedIPs cuando quedan fuera de las redes que
  ya enrutan (por ejemplo un servicio en la nube). Con túnel completo no cambia nada.
- **IPv6**: las direcciones AAAA se muestran pero no se aplican. El firewall del hub es solo IPv4;
  aplicar un `/128` sin filtrarlo abriría IPv6 sin control.

## DNS de los equipos
Con el **DNS interno prendido**, los equipos con acceso a un recurso con dominios reciben esos
dominios en `dns_routes` (configuración del cliente) apuntando al DNS del hub, para resolverlos por
el túnel. Los equipos que ya usan el hub como DNS (lo normal) no necesitan nada más. Si hay una
regla de reenvío con el mismo dominio, gana la regla.

## Comodines: solo DNS
El DNS del hub reenvía cualquier nombre, así que los nombres bajo un comodín **sí** se resuelven
por el túnel (`*.empresa.local` viaja como `empresa.local` en `dns_routes`). Lo que no se puede es
saber de antemano a qué IP van a resolver: un comodín **no abre nada** en el firewall ni en las
rutas. Sus IP pasan solo si caen dentro de otra red o destino permitido (por ejemplo, la red de la
oficina). Para abrir un servicio puntual, cargá su nombre exacto.

## Probar un acceso
Acceso → **Probar un acceso** acepta un dominio. Usa solo las IP guardadas (no resuelve): prueba
cada IPv4 y dice si pasa; si alguna se bloquea, nombra cuál. Avisa si el dominio no está en ningún
recurso, si todavía no se resolvió, si solo lo cubre un comodín o si solo tiene IPv6.

## API
- `POST /api/ip-groups/{id}/domains` `{name, protocol?, port_start?, port_end?, label?}` → 201.
- `DELETE /api/ip-groups/{id}/domains/{domain_id}` → 204.
- `POST /api/ip-groups/{id}/resolve` → 202 `{queued}`; 429 si se pidió hace menos de 30 s.
- `POST /api/ip-groups` acepta `domains`; las respuestas traen `domains` (con `resolved_ips`,
  `resolved_at`, `last_error`, `next_resolve_at`) y `domain_count`.
- `POST /api/access/check` acepta un dominio en `ip`; la respuesta suma `domain`, `resolved_ips`,
  `resolved_at` y `blocked_ip`.

Todo se audita sobre el recurso (`ip_group.domain.create`, `ip_group.domain.delete`,
`ip_group.resolve`). El provider de Terraform todavía no maneja dominios.
