# Logs de flujo — diseño

## Para qué

El ítem 7 de la comparativa contra NetBird y Netmaker cubre dos cosas. Esta parte es la de logs de flujo; el SSH por la red queda para cuando se trabaje en el repo de las apps.

Hoy NetLoom registra eventos de conexión: handshakes, caídas y reglas aplicadas. No registra qué hizo cada equipo una vez conectado. Un administrador quiere poder contestar, después del hecho, preguntas como:
- "¿A qué se conectó la notebook de Juan el martes?"
- "¿Quién entró al 10.10.10.5:22?"

Es una pregunta de auditoría y de diagnóstico. Lo ofrecen NetBird (*traffic events*) y Tailscale (*network flow logs*).

## Objetivos

- Registrar en el hub cada conexión que abre un equipo de la VPN. De cada una se guarda:
  - protocolo;
  - origen y destino, con sus puertos;
  - inicio y fin;
  - bytes y paquetes en cada sentido.
- Verlos en el panel, en Actividad → Flujos. Se puede filtrar por equipo, destino, puerto, protocolo y rango de fechas, y exportar a CSV.
- Cada organización ve solo los flujos de sus equipos; el superadmin ve todo.
- Viene apagado de fábrica. El superadmin lo prende en Sistema → Servidor y elige la retención (1–90 días, 7 por defecto).

## No objetivos

- **Tráfico mesh directo entre equipos.** No pasa por el hub, así que el hub no lo ve. Queda documentado como límite; cubrirlo es trabajo de las apps.
- **Contenido de los paquetes**, DNS consultado o URLs.
- **Alertas sobre flujos** y exportación a un SIEM en vivo. El CSV alcanza por ahora.
- **Conexiones que no abre un equipo de la VPN.** Una LAN que llega a un equipo, o el hub que se conecta a algo, no se registran. Lo que se registra es lo que abrió cada equipo.

## Anti-objetivos

- **Que activarlo frene o corte la VPN.** El recolector corre aparte, y si falla se reintenta solo, sin tocar wg ni iptables.
- **Que la base crezca sin límite.** Se aplican tres frenos: retención con borrado periódico, el ruido de DNS hacia el propio hub descartado y un tope de memoria para flujos abiertos.
- **Que una organización vea flujos de otra.**

## Enfoques considerados

1. **Eventos de conntrack (`conntrack -E`)**. Elegido.
   - El kernel avisa cuando se abre (NEW) y cuando se cierra (DESTROY) cada conexión. Con `nf_conntrack_acct` el cierre trae bytes y paquetes.
   - No hay que tocar las reglas de iptables, y el binario `conntrack` ya está en la imagen.
   - Se ve todo lo que cruza el hub: FORWARD y también lo que va al hub mismo.
2. **Reglas NFLOG en iptables con ulogd.** Suma un demonio y reglas nuevas en la cadena que ya administramos. Más piezas que pueden romper el firewall, para el mismo dato.
3. **Leer `conntrack -L` cada N segundos.** Pierde las conexiones cortas y no da bytes finales confiables.

## Diseño

### Datos

Tabla nueva `flow_logs`:

| Campo | Contenido |
|---|---|
| `id` | |
| `org_id` | |
| `peer_id` | FK a peers, `SET NULL` al borrar el equipo |
| `peer_name` | Foto del nombre, para que el registro siga leyéndose si se borra el equipo |
| `user_id` | Dueño del equipo; nullable, sin FK |
| `protocol` | `tcp`, `udp`, `icmp`, u otro texto |
| `src_ip`, `src_port`, `dst_ip`, `dst_port` | Los puertos son nullable (icmp) |
| `started_at`, `ended_at` | Ambos nullable; abierta = sin `ended_at` |
| `bytes_out`, `bytes_in`, `packets_out`, `packets_in` | Out = del equipo al destino; nullable hasta el cierre |
| `ct_id` | Id de conntrack, solo para emparejar NEW con DESTROY |

Índices sobre (`org_id`, `started_at`), `peer_id`, `dst_ip` y `ct_id`.

`server_config` suma dos campos: `flow_logs_enabled` (bool, false) y `flow_logs_retention_days` (int, 7).

Al borrar una organización se borran también sus `flow_logs`.

### Recolector

Vive en `app/services/flow_log_service.py` y tiene estas piezas:
- **`parse_event(línea)`** convierte una línea de `conntrack -E -o timestamp,id` en un evento:
  - tipo, id, protocolo, la tupla original y los contadores de cada sentido, y la hora del evento;
  - toma como id el último `id=` de la línea, porque icmp trae su propio `id=` dentro de la tupla;
  - una línea que no entiende devuelve `None`, nunca una excepción.
- **`Resolver`** sabe qué equipo es cada IP de origen: la IP asignada del equipo, o las subredes de un sitio (`remote_subnets`).
  - Ante varias coincidencias gana la más específica.
  - Se recarga cada 60 s.
- **`FlowRecorder`** junta eventos y los escribe en lote:
  - Solo guarda flujos cuyo origen original es un equipo y descarta DNS (puerto 53) hacia las IPs del propio hub.
  - Un NEW inserta una fila abierta y recuerda `ct_id → fila`.
  - Un DESTROY con fila conocida la cierra con los bytes.
  - Un DESTROY sin NEW visto (empezó antes del recolector) inserta la fila completa con `started_at` vacío.
  - El mapa de abiertos tiene un tope de 50 000; al pasarlo se olvida el más viejo, que queda abierto en la base.
- **`purge(db, días)`** borra lo terminado o empezado antes de la retención. Las filas abiertas más viejas que la retención también se borran.
- **El bucle `watch_flows`** en `main.py` funciona así:
  - Solo corre en el líder y con la función prendida.
  - Antes de arrancar intenta activar `net.netfilter.nf_conntrack_acct=1`. Si no puede, deja un aviso y sigue: los bytes quedan vacíos.
  - Lanza `conntrack -E -e NEW,DESTROY -o timestamp,id` y escribe en lote cada 2 s.
  - Cada 10 s revisa si sigue siendo líder y si la función sigue prendida; si no, mata el proceso.
  - Si el proceso muere, guarda el error y reintenta a los 30 s.
  - Purga una vez por hora.
  - El estado (`running`, `last_error`) queda en memoria para el panel.

### API

- `GET /api/flow-logs` (admin, alcance de la organización).
  - Filtros: `peer_id`, `dst` (contiene, sobre `dst_ip`), `dst_port`, `protocol`, `since` y `until` (ISO).
  - Paginación: `limit` (≤500, 100 por defecto) y `offset`.
  - Ordena por `started_at` descendente, con las filas sin inicio al final.
- `GET /api/flow-logs/export.csv`, con los mismos filtros y un tope de 50 000 filas.
- `GET` y `PUT /api/system/flow-logs` (superadmin).
  - `GET` devuelve `{enabled, retention_days, running, last_error}`.
  - `PUT` recibe `{enabled, retention_days}`, valida que la retención esté entre 1 y 90, y queda en la auditoría como `flow_logs.settings`.

### Panel

- **Actividad, pestaña nueva "Flujos".**
  - Filtros arriba y la tabla abajo, con estas columnas: inicio, equipo, protocolo, destino:puerto, duración, ↑ bytes, ↓ bytes.
  - Un botón "Exportar CSV".
  - Si está apagado, la pestaña muestra un aviso. Al superadmin le explica dónde prenderlo.
- **Sistema → Servidor**: un bloque "Logs de flujo" con el interruptor, la retención y el estado del recolector (corriendo, o el último error).

### Documentación

- `docs/FLOW-LOGS.md`: qué registra, el límite del mesh, la retención y el impacto en privacidad.
- Entradas en CHANGELOG y ROADMAP.

## Lo que queda al implementador

- Los nombres internos.
- El formato exacto de las columnas del CSV.
- El estilo de la tabla, siguiendo las pestañas existentes de Actividad.
