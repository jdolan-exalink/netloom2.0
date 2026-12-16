# Vencimiento de sesión de los equipos — diseño

## Por qué
NetBird tiene "login expiration": un equipo que agregó una persona deja de tener acceso a los N
días hasta que esa persona vuelve a iniciar sesión (con SSO o contraseña). En NetLoom, una vez
que la app tiene su refresh token, el equipo queda con acceso mientras la cuenta esté activa: una
notebook perdida o una persona que ya no usa la VPN sigue entrando. Esto lo cierra.

## Qué ve el administrador
- **Acceso → Postura**, tarjeta **Vencimiento de sesión**: interruptor (apagado por defecto) y
  período en días (1–180, 30 por defecto). Muestra cuántos equipos tienen la sesión vencida.
  Va en Postura y no en Ajustes → Servidor porque es una regla de acceso sobre los equipos de las
  personas, igual que la postura (que ya se mudó de Servidor a Acceso): corta el acceso del mismo
  modo, comparte la idea de "equipo exento" y el administrador la busca junto a ella.
- **Detalle del equipo**: "Sesión: vence en X días / vencida (pedile que inicie sesión)", el
  interruptor **Exento del vencimiento de sesión** y el botón **Pedir nuevo inicio de sesión**
  (vence la sesión ahora). Ambas acciones quedan en la auditoría.
- **Lista de equipos**: filtro "Sesión vencida" y una marca en la fila.

## Reglas
- Aplica solo a equipos de personas: `peer_type = roadwarrior`, no del sistema, con dueño, dueño
  que no es una máquina (`auth_source != "machine"`, los que entran con clave de alta) y no
  marcado `session_expiry_exempt`. Sitios, routers y máquinas nunca vencen.
- Ajuste **de todo el servidor** (`server_config.session_expiry_days`, NULL = apagado), como la
  postura: la postura también es de todo el servidor y SSO, MFA y aprobación de equipos también.
  Por organización queda para cuando esos ajustes lo sean.
- **El reloj** (`peers.session_started_at`): arranca en el último inicio de sesión interactivo
  desde ese equipo: `POST /login` (contraseña/AD) o `POST /sso/poll` (SSO). Con aprobación de
  equipos, solo si la sesión quedó atada a la clave aprobada del equipo (o es su primer alta):
  otra computadora con la contraseña no le renueva la sesión al equipo. `POST /refresh` **no**
  lo extiende. Un equipo nuevo arranca con la hora de alta.
- Vence cuando `ahora >= session_started_at + días`, o si `session_started_at` es NULL (el
  administrador pidió un nuevo inicio de sesión).
- **Al prender el ajuste** (de apagado a prendido) los equipos sin sesión registrada (los de
  antes de esta versión) arrancan el reloj en ese momento. Los que ya tienen un inicio de sesión
  registrado siguen ese reloj: la tarjeta muestra antes de guardar cuántos quedarían vencidos
  (`would_expire`, con `?days=N`). Cambiar los días con el ajuste prendido no reinicia nada. Apagarlo devuelve
  el acceso a todos (y olvida los pedidos de nuevo inicio de sesión).
- **Estado guardado** (`peers.session_expired`), como `posture_status`: lo que se aplicó. Lo
  recalcula una tarea periódica (la misma vuelta de alertas, solo en el líder de HA), cada
  contacto de la app (`/config`, `/status`, `/config/version`) y cada cambio de ajustes o de
  exención. Al cambiar se reaplican permisos una vez (rutas, firewall del hub, mesh).

## Qué pasa al vencer
- **Sin ningún acceso**: ni redes de remediación. `compile_access` → nada (firewall prendido o
  apagado: el hub tira todo lo que entra del equipo); `compile_client_allowed_ips` → `[]`; sin
  enlaces mesh, y los demás no se enlazan con él. El equipo recibe una revisión nueva.
- Se revocan los refresh tokens de cliente del dueño y sale `session_revoked` con
  `reason: "session_expired"` por el socket de eventos.
- `POST /refresh` devuelve **401** (`Device session expired: sign in again`): las apps ya
  tratan ese 401 como "iniciar sesión de nuevo", así que una app vieja termina en su pantalla de
  login a más tardar cuando vence su access token (60 min). El access token sigue sirviendo hasta
  entonces para que una app nueva lea el motivo:
  - `GET /config` y `GET /config/version`: `session_expired: bool` y `session_expires_at`.
  - `POST /status` (heartbeat): `session_expired: bool` en la respuesta.
- La regla de una sola sesión (409) no frena el nuevo inicio de sesión de un equipo vencido.
- Un nuevo inicio de sesión devuelve el acceso en el momento (reaplica permisos).

## Cómo
- Migración: `server_config.session_expiry_days` (int NULL), `peers.session_started_at`
  (DateTime NULL), `peers.session_expired` y `peers.session_expiry_exempt` (bool, false).
- `services/session_expiry_service.py`: `applies`, `due`, `expired`, `expires_at`, `refresh`,
  `start`, `require_login`, `enable`.
- API: `GET/PUT /api/system/session-expiry` (admin); `PUT /api/peers/{id}/session-expiry-exempt`,
  `POST /api/peers/{id}/require-login`. `PeerResponse` suma `session_expiry_applies`,
  `session_started_at`, `session_expires_at`, `session_expired`, `session_expiry_exempt`.

## Fuera de alcance
- Por organización. Aviso previo a la persona ("vence en 2 días"): las apps pueden mostrarlo con
  `session_expires_at`. Vencimiento de sesiones del panel (ya tienen su propio vencimiento).

## Enfoques descartados
- Calcular el vencimiento con la hora en cada compilación sin guardar estado: la compilación
  dependería del reloj y la tarea periódica no tendría cómo saber qué cambió para reaplicar.
- Responder 401 a todo el cliente apenas vence (como `sessions_revoked_at`): las apps nuevas no
  podrían leer el motivo; con el refresh en 401 las viejas igual terminan en el login.
- Cuarentena de postura con redes de remediación: una sesión vencida no tiene nada que
  remediar en la red, solo volver a iniciar sesión (que va por la API de cliente, fuera del túnel).
