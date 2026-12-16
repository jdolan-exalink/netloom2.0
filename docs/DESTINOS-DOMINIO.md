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
- Respeta el TTL de la respuesta, entre **1 minuto y 1 hora** (5 minutos si no trae TTL). Usa
  EDNS0 y, si la respuesta llega truncada, la repite por TCP (si tampoco puede, nunca achica lo
  guardado con una respuesta parcial). Solo cuentan las direcciones del nombre pedido o de su
  cadena de CNAME.
- **DNS que rotan (round-robin, CDN):** una IPv4 que apareció en una respuesta sigue aplicada
  durante el doble del TTL acotado, y al menos 10 minutos, aunque las respuestas siguientes no la
  traigan. Se guardan hasta **32 IP** por dominio (las vistas más recientemente) y la hora de la
  última resolución.
- Cada pasada tiene un límite de 20 s y resuelve hasta 8 nombres a la vez; lo que no alcanza queda
  para la siguiente. Cada dominio se guarda por separado. Hasta 500 dominios por organización.
- Si falla, guarda el error (se ve en el recurso) y reintenta al minuto. Las **últimas IP buenas se
  mantienen hasta 24 h**; después se quitan y el recurso las muestra como descartadas.
- Cuando cambia el conjunto de IPv4 aplicadas de un dominio se reaplican los permisos, como
  cualquier cambio: firewall del hub y configuración de los equipos. Un cambio solo en IPv6 no
  reaplica nada.

## Qué IP nunca se aplican
Una respuesta DNS no puede abrir cualquier cosa. Se descartan, y el recurso las lista con el
motivo:
- loopback, sin especificar, multicast, link-local (incluida la de metadatos de la nube,
  169.254.169.254), reservadas y broadcast;
- las direcciones del propio hub, su endpoint (también las IP a las que resuelve el nombre del
  endpoint) y las subredes de la VPN (wg0 y las redes VPN extra);
- **IP privadas** (10/8, 172.16/12, 192.168/16, 100.64/10 y ULA `fc00::/7`) que vienen del DNS
  público. Se aceptan cuando el nombre lo resolvió el DNS de la organización (una regla de reenvío
  por dominio que lo cubre) o cuando el administrador marca en ese dominio **Confiar en IP privadas
  del DNS público** (apagado por defecto: quien controla el dominio podría apuntarlo a una red
  interna).

La IP del endpoint tampoco llega nunca a las AllowedIPs de un equipo: cortaría el túnel.
- **Resolver ahora** (en el recurso) pide una resolución en hasta 30 s (con dos hubs, la hace el
  activo en su próxima vuelta); se puede pedir una vez cada 30 segundos por recurso. Nunca se resuelve dentro de un pedido al panel ni al compilar las
  reglas: el compilador solo usa las IP guardadas.

## Qué abre
- Cada IPv4 resuelta es un destino `/32` del recurso, con sus puertos: una regla grupo → recurso
  que permite la abre en el firewall del hub y una que bloquea la cierra, igual que una IP cargada
  a mano (postura por regla y organizaciones incluidas).
- Los equipos con acceso reciben esas `/32` en sus AllowedIPs cuando quedan fuera de las redes que
  ya enrutan (por ejemplo un servicio en la nube). Con túnel completo no cambia nada. Con el
  firewall del hub apagado las rutas a dominios igual siguen las reglas.
- **Límite:** el hub aplica las IP que **él** vio. Si un equipo recibe otra IP para el mismo nombre
  (un DNS que rota muy rápido, un CDN que contesta distinto según quién pregunta, otro resolvedor),
  esa IP puede no estar permitida. Por lo mismo, **bloquear por dominio es de mejor esfuerzo**:
  para bloquear de verdad, usá las IP o subredes.
- **IPv6**: las direcciones AAAA se muestran pero no se aplican. El firewall del hub es solo IPv4;
  aplicar un `/128` sin filtrarlo abriría IPv6 sin control.

## DNS de los equipos
Con el **DNS interno prendido**, los equipos con acceso a un recurso con dominios reciben esos
dominios en `dns_routes` (configuración del cliente) apuntando al DNS del hub, para resolverlos por
el túnel. Los equipos que ya usan el hub como DNS (lo normal) no necesitan nada más.

La elección es la misma que hace el hub al resolver: si una regla de reenvío de la organización
cubre el nombre (el mismo dominio o uno de arriba) y le aplica al equipo (sus grupos), la ruta va a
los servidores de esa regla; si la regla ya figura en `dns_routes`, alcanza con ella. Si no, al DNS
del hub. Un equipo de otra organización en wg0 (donde el hub aplica solo las reglas de Default) va
directo a los servidores de la regla de su organización. Si la regla está limitada a grupos y el
equipo no está en ellos, el equipo resuelve por el hub (DNS de salida) mientras que el hub resolvió
con la regla: pueden no coincidir.

## Comodines: solo DNS
El DNS del hub reenvía cualquier nombre, así que los nombres bajo un comodín **sí** se resuelven
por el túnel (`*.empresa.local` viaja como `empresa.local` en `dns_routes`). Lo que no se puede es
saber de antemano a qué IP van a resolver: un comodín **no abre nada** en el firewall ni en las
rutas. Sus IP pasan solo si caen dentro de otra red o destino permitido (por ejemplo, la red de la
oficina). Para abrir un servicio puntual, cargá su nombre exacto.

## Probar un acceso
Acceso → **Probar un acceso** acepta un dominio. Usa solo las IP guardadas (no resuelve): prueba
cada IPv4 y dice si pasa; si alguna se bloquea, nombra cuál. Avisa si el dominio no está en ningún
recurso, si todavía no se resolvió, si solo lo cubre un comodín, si solo tiene IPv6 o, con el
firewall apagado, si el equipo no recibe ruta a alguna de sus IP.

## API
- `POST /api/ip-groups/{id}/domains` `{name, protocol?, port_start?, port_end?, label?,
  trust_public_private?}` → 201; 422 pasados los 500 dominios de la organización.
- `PATCH /api/ip-groups/{id}/domains/{domain_id}` `{trust_public_private?, label?}`.
- `DELETE /api/ip-groups/{id}/domains/{domain_id}` → 204.
- `POST /api/ip-groups/{id}/resolve` → 202 `{queued}`; 429 si se pidió hace menos de 30 s.
- `POST /api/ip-groups` acepta `domains`; las respuestas traen `domains` (con `resolved_ips`,
  `resolved_at`, `last_error`, `next_resolve_at`, `trust_public_private` y `dropped`
  `[{ip, reason}]`) y `domain_count`.
- `POST /api/access/check` acepta un dominio en `ip`; la respuesta suma `domain`, `resolved_ips`,
  `resolved_at` y `blocked_ip`.

Todo se audita sobre el recurso (`ip_group.domain.create`, `ip_group.domain.delete`,
`ip_group.domain.update`, `ip_group.resolve`). El provider de Terraform todavía no maneja dominios.

## Pendiente
- Registrar las respuestas A que el DNS del hub les da a los equipos, para aplicar también esas IP
  (cerraría el límite de arriba).
- IPv6 en el firewall del hub.
- Provider de Terraform.
