# Destinos por dominio — diseño

## Por qué
Un recurso hoy es una lista de IP/CIDR (con puertos opcionales). NetBird permite cargar un
recurso de red por dominio (`intranet.empresa.com`, `*.empresa.local`): el router lo resuelve y
el acceso sigue al nombre aunque cambie la IP. Con NetLoom hay que mirar la IP a mano y
actualizarla cuando cambia.

## Qué ve el administrador
- **Acceso → Recursos**, editor del recurso: cada destino puede ser **IP o subred** (como hoy) o
  **Dominio**: un nombre exacto (`intranet.empresa.com`) o un comodín (`*.empresa.local`), con
  los mismos puertos/protocolo y nombre opcional.
- Cada dominio exacto muestra las IP resueltas, cuándo se resolvió por última vez y el error de
  la última resolución si la hubo. Un comodín se marca "solo DNS" con la explicación.
- Botón **Resolver ahora** por recurso (limitado: una vez cada 30 s por recurso).
- **Probar un acceso** acepta un dominio como destino.

## Reglas
- **Modelo (decisión propia: tabla hermana).** `ip_group_domains` (id, ip_group_id, name,
  protocol, port_start, port_end, label, resolved_ips JSON, resolved_at, last_attempt_at,
  next_resolve_at, last_error, created_at); único por (recurso, nombre, protocolo, puertos). No
  se reusa `ip_group_entries.ip_address`: varios lugares (compilador, Terraform, iptables) leen
  ese campo como IP y un nombre ahí terminaría en `iptables -d <nombre>` (iptables resolvería
  en el momento de cargar la regla).
- **Validación:** sin esquema, ruta, puerto, espacios ni `@`; minúsculas, sin punto final; IDNA
  (`ñandú.com` → `xn--and-6ma2c.com`, se guarda en ASCII); etiquetas LDH de 1–63, total ≤ 253;
  al menos dos etiquetas; no puede ser una IP. Comodín solo como `*.` inicial y con al menos dos
  etiquetas detrás (`*.empresa.local` sí, `*.local` no). No puede estar dentro del dominio de la
  VPN (esos nombres ya los contesta el hub).
- **Resolución (solo nombres exactos):** un loop en segundo plano, **solo en el líder** (como
  `watch_mdm`), cada 30 s o antes si alguien pidió "Resolver ahora" o agregó un dominio, resuelve
  los dominios vencidos (`next_resolve_at` nulo o pasado), A y AAAA, con los DNS del hub: los
  mismos que usa el DNS interno para reenviar (`dns_upstream` o `/etc/resolv.conf`). **Decisión
  propia:** si una regla de reenvío por dominio (split DNS) de la organización del recurso cubre
  el nombre, se usan sus servidores (así `intranet.corp.local` se resuelve con el DNS de la
  empresa).
- **Decisión propia:** sin dependencia nueva: un cliente DNS mínimo (consulta UDP y lectura de
  la respuesta con compresión de nombres) para tener el TTL; `getaddrinfo` no lo da.
- **TTL:** el menor TTL de la respuesta, acotado a [60 s, 1 h]; 5 min si la respuesta no trae
  TTL. Se guarda la lista ordenada (IPv4 primero), la hora de resolución y se agenda la próxima.
- **Tope:** 32 IP por dominio (las primeras de la lista ordenada).
- **Fallas:** se guarda el error (`last_error`, visible en el panel) y se reintenta en 60 s. Las
  últimas IP buenas se conservan hasta 24 h después de la última resolución exitosa; pasado eso
  se vacían.
- **Reaplicar:** si cambió el conjunto de IP de algún dominio, el loop llama a
  `apply_permission_changes` (el mismo camino que cualquier cambio de permisos): revisiones de
  los clientes y firewall del hub.
- **La resolución nunca corre en un request ni en el compilador.** El compilador solo lee
  `resolved_ips`. "Resolver ahora" y "agregar dominio" solo marcan el dominio como vencido y
  despiertan el loop (en un nodo pasivo, el líder lo toma en su próxima vuelta).
- **Compilador:** cada IPv4 guardada de un dominio es un destino `/32` del recurso, con los
  puertos del dominio; sigue exactamente las mismas reglas que una IP cargada a mano (allow,
  deny, postura por regla, multitenancy). **Decisión propia (IPv6):** las AAAA se resuelven, se
  guardan y se muestran, pero **no se aplican**: el firewall del hub es solo IPv4 (`iptables`),
  así que un `/128` rompería `iptables-restore`, y mandarlo a AllowedIPs sin filtro en el hub
  abriría IPv6 sin control. El panel lo dice.
- **AllowedIPs del cliente:** hoy los túneles divididos reciben las redes de la organización y
  la subred VPN; un recurso fuera de las redes no se enruta. **Decisión:** las `/32` de dominios
  que el equipo puede alcanzar según sus reglas (`compile_access(force_policies=True)`, así
  también con el firewall apagado) y que no caen dentro de una ruta que ya tiene se suman a sus
  AllowedIPs. No con túnel completo (ya tiene 0.0.0.0/0), ni en cuarentena ni con la sesión
  vencida. Solo se calcula si la organización tiene algún dominio con IP guardadas.
- **DNS de los equipos:** los equipos con una regla allow hacia un recurso con dominios (que
  aplica: postura, multitenancy) reciben en `dns_routes` (`GET /api/v1/client/config`)
  `{domain, servers: [IP del hub]}` — la IP del hub de su red VPN —, así los nombres se resuelven
  por el túnel. Comodín `*.empresa.local` → `domain: "empresa.local"` (las reglas de
  `dns_routes` ya valen para el dominio y todo lo que cuelga). Requiere el DNS interno prendido;
  si está apagado no se agregan (el hub no escucha). Si ya hay una regla de reenvío con el mismo
  dominio, gana esa.
- **Comodines:** el DNS del hub reenvía cualquier nombre a sus DNS de salida (o a la regla de
  reenvío que lo cubra), así que los nombres bajo un comodín **sí** se resuelven por el túnel;
  lo que no se puede es conocer sus IP de antemano. Entonces un comodín es **solo DNS**: no abre
  nada en el firewall ni en AllowedIPs; sus IP pasan solo si caen dentro de otra red o destino
  permitido. El panel lo explica.
- **Probar un acceso:** `POST /api/access/check` acepta en `ip` un dominio. Se busca en los
  recursos de la organización del equipo, solo con datos guardados (nunca resuelve). Nombre
  exacto con IP → se prueba cada IPv4; resultado permitido si todas lo están (si no, el de la
  primera bloqueada), con `domain`, `resolved_ips` y `resolved_at`. Sin IP guardadas →
  `reason: "domain_unresolved"`; solo coincide un comodín → `"domain_wildcard"`; en ningún
  recurso → `"domain_unknown"`; solo IPv6 → `"domain_ipv6_only"`.
- **Organización y auditoría:** como los recursos: todo pasa por el recurso
  (`get_scoped_or_404`), las acciones se auditan con `target_type="ip_group"`
  (`ip_group.domain.create`, `ip_group.domain.delete`, `ip_group.resolve`).

## API (admin, por organización)
- `IpGroupResponse` suma `domains: [IpGroupDomainResponse]` y `domain_count`
  (`entry_count` sigue contando solo IP).
- `IpGroupCreate` acepta `domains: [{name, protocol, port_start, port_end, label}]`.
- `POST /api/ip-groups/{id}/domains` → 201; `DELETE /api/ip-groups/{id}/domains/{domain_id}` → 204.
- `POST /api/ip-groups/{id}/resolve` → 202 `{queued}`; 429 si se pidió hace menos de 30 s.
- `IpGroupDomainResponse`: `id, ip_group_id, name, wildcard, protocol, port_start, port_end,
  port_label, label, resolved_ips, resolved_at, last_attempt_at, next_resolve_at, last_error,
  created_at`.

## Migración
`d0a1e5000001_domain_destinations.py`, `down_revision = "9057e0c40001"`. Solo crea la tabla
(SQLite y PostgreSQL).

## Correcciones de la revisión
- **Qué abre una respuesta:** se descartan (y se muestran con el motivo) loopback, sin especificar,
  multicast, link-local (metadatos), reservadas, broadcast, el hub, su endpoint (también resuelto)
  y las subredes VPN. Privadas (RFC1918, 100.64/10, ULA) solo si resolvió una regla de reenvío de
  la organización o con la opción por dominio "Confiar en IP privadas del DNS público" (apagada).
  La IP del endpoint nunca va a AllowedIPs.
- **Rotación:** las IPv4 vistas quedan max(2×TTL acotado, 10 min), hasta 32, las más recientes;
  solo se reaplica si cambia el conjunto IPv4. Permitir por dominio puede no cubrir IP que el
  equipo obtiene y el hub no vio; bloquear por dominio es de mejor esfuerzo.
- **Misma elección de DNS** para el equipo y el hub: regla de reenvío que cubre el nombre y aplica
  al equipo → sus servidores (o ya listada); si no, el hub.
- **Costo:** una consulta de guarda; una sola compilación forzada por equipo compartida entre
  AllowedIPs y `dns_routes`; sin logs por equipo en esa compilación.
- **Cliente DNS:** pregunta verificada, cadena de CNAME, EDNS0 1232, TCP si viene truncada (sin
  achicar con una respuesta parcial), socket UDP conectado que ignora IDs ajenos.
- **Pasadas:** 20 s, 8 hilos, commit por dominio (un borrado en paralelo no deshace el resto),
  500 dominios por organización.
- **Panel:** "Probar un acceso" con el firewall apagado mira las rutas; IP descartadas tras 24 h;
  "hasta 30 s"; los dominios de un recurso también denegado no van a `dns_routes`.

## Fuera de alcance
- Registrar las respuestas A que el DNS del hub sirve a los equipos.
- Provider de Terraform (`netloom_ip_group` con dominios): siguiente paso.
- IPv6 en el firewall del hub (y con eso los `/128`).
- Resolver comodines (haría falta ver las respuestas del DNS del hub y abrir el firewall al
  vuelo, como el "DNS routing" de NetBird).
- Split DNS nativo en las apps: el dato ya viaja en `dns_routes`.
