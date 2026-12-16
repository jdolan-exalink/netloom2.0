# Postura por ubicación, red y proceso — diseño

## Por qué
Los checks de postura por regla (spec `2026-12-16-postura-por-regla-design.md`) cubren lo que el
equipo dice de sí mismo (sistema, disco, antivirus, firewall, MDM/EDR). NetBird suma tres
requisitos más: **geolocalización**, **rango de red del equipo** y **proceso corriendo**. Con
ellos un admin puede decir "Producción solo desde Argentina y Uruguay", "Contabilidad no desde la
red de invitados" o "el wiki solo con el EDR corriendo".

## Qué ve el administrador
- **Acceso → Postura → Checks por regla**: el formulario suma tres secciones opcionales.
  - **Ubicación**: "Permitir solo estos países" o "Bloquear estos países" y un selector de países
    (nombres con `Intl.DisplayNames` en el idioma del panel) que arma chips.
  - **Red**: dos listas de CIDR, cada una con su acción (permitir solo / bloquear):
    **IP pública** (la IP de origen que ve el hub) y **Redes locales** (las que informa la app).
    Cada CIDR se valida al agregarlo.
  - **Procesos**: por plataforma (Windows, macOS, Linux) una lista de rutas o nombres que tienen
    que estar corriendo.
- La lista de checks resume los requisitos nuevos ("País: AR, UY", "IP pública: 2 rangos",
  "Procesos: 1").
- **Acceso → Postura** muestra el estado de la base GeoIP: cargada (tipo y fecha de compilación),
  o no cargada y cómo cargarla. Sin base, los checks con ubicación avisan que ningún equipo los
  cumple.
- **Detalle del equipo**: IP pública detectada, de dónde salió (WireGuard o API) y el país; el
  resultado de cada check ya lista sus fallas (también las nuevas, con el porqué).

## Reglas
- **Ubicación** (`location: {action: "allow"|"deny", countries: ["AR", …]}`). El país sale de la
  IP pública del equipo buscada en una base **mmdb de países** (GeoLite2-Country o DB-IP Country
  Lite) que provee el admin. Allow: el país tiene que estar en la lista. Deny: no tiene que estar.
  País desconocido (sin base, IP desconocida, IP privada/CGNAT, IP que no figura): **no cumple**
  en los dos casos, y el mensaje dice por qué.
- **Red** (`network: {public: {action, cidrs} | null, local: {action, cidrs} | null}`).
  - *IP pública*: allow = la IP tiene que estar en algún rango; deny = en ninguno. IP desconocida:
    no cumple.
  - *Redes locales* (`local_networks` del reporte). **Decisión propia:** allow exige que alguna
    red local esté **contenida** en algún rango; deny falla si alguna red local se **superpone**
    con algún rango. En los dos casos es la lectura más estricta. Una app que no manda
    `local_networks` (vieja) es "sin dato": no cumple.
- **Procesos** (`processes: {"windows": ["C:\\…\\agent.exe"], "macos": [...], "linux": [...]}`,
  hasta 16 por plataforma). Todos los de la plataforma del equipo tienen que estar corriendo. La
  app informa `processes: {"<lo pedido>": true|false}`; lo que falta es "sin dato" y no cumple.
  **Decisión propia:** si el check no pide procesos para la plataforma del equipo (por ejemplo un
  Android) ese requisito no aplica; si pide procesos y el reporte no trae `os`, no cumple. Android
  e iOS no admiten procesos (las apps no pueden verlos).
- Todo se evalúa en `posture_service.evaluate` (misma lista de fallas `{check, message}`, con
  `check` = `location`, `network_public`, `network_local`, `process`). Como hoy, sin reporte
  fresco (24 h) el resultado es "sin dato" para todo el check.
- Una lista vacía es "sin requisito" (se guarda `null`), no "nadie cumple".

## IP pública del equipo
- **Decisión propia:** se guarda en el equipo (`peers.public_ip`, `public_ip_source`,
  `public_ip_at`). Hoy nadie la guardaba: `wg show` la da en vivo y la API solo la usa para
  auditar.
- Fuente 1, **WireGuard**: el endpoint de `wg show`, leído en la vuelta de alertas (cada
  `NETLOOM_ALERT_INTERVAL`, 60 s) solo para equipos en línea. Fuente 2, **API**: la IP de cada
  heartbeat (`POST /api/v1/client/status`). Se ignoran IPs que no son públicas (loopback del
  relay TLS, la IP del túnel cuando la API viaja por él, privadas, CGNAT).
- La de WireGuard manda: el heartbeat solo la reemplaza si la de WireGuard tiene más de 15 min
  (el poller la vuelve a sellar cada 10 min mientras el equipo esté en línea). Así un equipo
  dual-stack (WireGuard por IPv4, API por IPv6) no salta de una a otra.
- **Reevaluar** solo cuando la IP cambia de verdad y la organización del equipo tiene algún check
  con ubicación o IP pública: `posture_service.refresh([equipo])`, que reaplica permisos si cambió
  algo que una regla pide.
- **Base GeoIP**: `NETLOOM_GEOIP_DB_PATH` (por defecto `<carpeta de datos>/geoip-country.mmdb`,
  junto a la base de NetLoom). Se lee con el paquete `maxminddb`; se recarga sola cuando el
  archivo cambia (la vuelta de alertas lo mira) y entonces se reevalúan los equipos de
  organizaciones con checks de ubicación. **No se incluye ni se descarga ninguna base** (licencias
  de MaxMind/DB-IP): la documentación explica cómo bajarla.

## API
- `GET/POST/PATCH /api/posture-checks`: `location`, `network`, `processes` (validados: códigos
  ISO de 2 letras, CIDR normalizados, rutas de hasta 512 caracteres). En `PATCH`, `null` borra el
  requisito.
- `GET /api/posture-checks/geoip` → `{loaded, path, database_type, build_date, error}`
  (`path` solo para cuentas de sistema).
- Equipos (`PeerResponse`): `posture_public_ip`, `posture_public_ip_source`,
  `posture_public_ip_at`, `posture_country`.
- Cliente: el reporte suma `local_networks` (hasta 32 CIDR; los inválidos se descartan, una IP
  con prefijo se normaliza a su red) y `processes` (hasta 64). `GET /config` suma
  `posture.processes`: la lista de lo que la app tiene que mirar (los checks de su organización,
  para su plataforma; si no se sabe la plataforma, todas). Clientes viejos ignoran el campo.

## Postura global
**Decisión propia: no se agregan a la postura global.** La global en modo "enforce" pone en
cuarentena todo el equipo; un requisito de ubicación sin base GeoIP cargada (o con una IP de
CGNAT) dejaría a todos en cuarentena, y "solo desde Argentina" es una decisión por recurso, no
del servidor entero. NetBird también los tiene solo por política. Así la migración toca solo
`posture_checks` y `peers`, y el formulario global no cambia.

## Migración
`6e0c0de00001` (después de `9057e0c40001`): `posture_checks.location`, `.network`, `.processes`
(JSON, nulos) y `peers.public_ip`, `.public_ip_source`, `.public_ip_at` (nulos). SQLite y
PostgreSQL.

## Fuera de alcance
- Apps (repo netloom2.0-client): mandar `local_networks` y `processes`, leer `posture.processes`.
  Queda documentado en `docs/CLIENT_API.md`.
- Terraform.
- Ubicación por ciudad o ASN.

## Correcciones de la revisión
- **IP vieja = sin dato.** Una IP pública que no se vuelve a ver en `public_ip_fresh` (30 min, o
  dos ventanas de WireGuard si `NETLOOM_ALERT_INTERVAL` es más largo) pasa a "stale": ubicación e
  IP pública no se cumplen. Elegí 30 min porque un equipo conectado se re-sella cada 5 min (poller
  o heartbeat) y la ventana de WireGuard es de 15: dos ventanas sin verlo es que se fue. La vuelta
  de alertas reevalúa a los equipos cuya IP se vence con un check todavía cumplido; volver a verla
  reevalúa.
- Ventanas derivadas del intervalo de alertas (`t = max(15 s, NETLOOM_ALERT_INTERVAL)`): re-sellado
  5·t, preferencia de WireGuard/relay 15·t, frescura máx(30 min, 30·t).
- **Relay TLS:** registra el par TCP como IP pública (fuente `relay`, misma prioridad que
  WireGuard) al conectar y cada 5 min; sin peer id, el único equipo activo del usuario.
- **IPv4/IPv6:** **decisión propia:** el heartbeat no cambia de familia mientras la IP guardada
  esté fresca; WireGuard y el relay sí pueden.
- **Heartbeat nunca rechazado** por `local_networks` (normalizadas, sin las subredes del túnel,
  sin repetidas, ordenadas y recortadas a 32) ni por `processes` (se descarta lo inválido y lo que
  pase de 64). Una organización pide como máximo 64 procesos distintos en total (422 al crear o
  editar un check que lo supere), así `GET /config` nunca pide más de lo que el heartbeat acepta.
- **Cambios de procesos:** `config_changed` por el socket de eventos a los equipos de la
  organización, y la respuesta del heartbeat trae `posture.processes`.
- **Base GeoIP:** se lee entera a memoria (`MODE_MEMORY`); el lector viejo no se cierra (lo pueden
  estar usando); cualquier proceso vuelve a mirar el archivo cada 60 s; una copia rota deja la
  última buena; se recomienda reemplazarla con `mv` atómico.
- **Costo:** sin checks de ubicación ni de IP pública, la vuelta de alertas no hace `wg show` ni
  toca equipos.
- **Países:** se validan contra ISO 3166-1 alfa-2 más `XK` ("UK" y "XX" son 422).
- `FORWARDED_ALLOW_IPS="*"` permite falsear la IP del heartbeat con `X-Forwarded-For`: documentado.
