# Exportar eventos (SIEM) — diseño

## Por qué
NetBird manda los eventos de actividad a un SIEM (Datadog, Splunk, Elastic, Sentinel…). NetLoom
guarda una auditoría completa en su base, pero para verla hay que entrar al panel. Las empresas
quieren esos eventos en el lugar donde ya correlacionan todo lo demás, sin scripts que lean la base.

## Qué ve el superadministrador
Gestión → Integraciones suma la tarjeta **Exportar eventos (SIEM)** (en "Automatización y
métricas"): "Conectada" si hay al menos un destino activo, y **Configurar** lleva a
`/system/siem` (solo cuentas de sistema, como SSO).

La página lista los destinos: nombre, tipo, activo o pausado, último envío bien, último error,
eventos en cola y descartados. Acciones: **Probar** (manda un evento de prueba y dice si llegó),
**Editar**, **Pausar/Activar** y **Borrar** (con confirmación). Formulario de alta y edición:

- **Webhook HTTPS**: URL (solo `https://`), encabezado de autenticación opcional (nombre y valor,
  p. ej. `Authorization: Bearer …` o `DD-API-KEY: …`), secreto HMAC opcional y formato del cuerpo
  (arreglo JSON o NDJSON, una línea por evento).
- **Syslog**: host, puerto, transporte (UDP, TCP o TCP+TLS), formato (JSON o CEF), facility y CA
  propia opcional (PEM) para TLS.
- **Filtros**: organizaciones (todas o una lista), prefijos de acción (p. ej. `device.`,
  `auth.`; vacío: todas) y "Incluir eventos de conexión" (apagado por defecto).

## Eventos
Se exportan las entradas de auditoría (todas pasan por `audit_service.log`) y, si el destino lo
pide, los eventos de conexión (`connection_logs`, acción `connection.<event_type>`). Los eventos
de conexión van aparte porque el hub registra un handshake por equipo en cada vuelta: llenarían el
SIEM sin que nadie lo haya pedido.

Formato estable, `version: 1`:

```json
{"version": 1, "id": "audit:812", "type": "audit", "timestamp": "2026-12-16T13:05:09.123Z",
 "org_id": 1, "org_name": "Default",
 "actor": {"user_id": 3, "username": "ana", "ip": "203.0.113.7", "device_id": null},
 "action": "device.approve",
 "target": {"type": "device", "id": 41, "name": "ana-nb"},
 "details": {...}, "changes": {...}, "severity": "info"}
```

- `id` es texto (`audit:<id>` o `connection:<id>`): las dos tablas tienen ids propios y el SIEM
  puede deduplicar con él (un reintento puede mandar el mismo evento dos veces).
- `timestamp` es el momento en que se encoló, en UTC con `Z`.
- `changes` (el antes/después de las actualizaciones) y `severity` (info/warning/error/critical,
  de los eventos de conexión; auditoría siempre info) son agregados míos.
- `details` ya viene sin secretos; igual se tapan las claves conocidas (`password`, `secret`,
  `token`, `private_key`…) por las dudas.
- El evento se arma al encolar (foto del momento: si después borran el equipo, el nombre queda).

## Entrega
- **Outbox**: en la misma transacción que la auditoría se agrega una fila por destino activo
  cuyos filtros aceptan el evento. Si no hay destinos, una consulta y nada más. Armar el evento
  nunca rompe el pedido: un error se registra en el log y la auditoría se guarda igual.
- **Worker** (solo el líder en HA, como alertas y MDM): cada 5 s toma hasta 100 filas pendientes
  por destino y las manda en un solo envío (webhook: un POST; syslog: una conexión, un mensaje por
  evento). Bien: `delivered`. Mal: reintento con espera exponencial (30 s, 1 min, 2 min… tope
  1 h); a los 12 intentos (~6 h) la fila queda `failed`. Un destino lento no frena a los demás más
  que el timeout de 10 s.
- **Tope**: 100 000 filas pendientes por destino; las más viejas se descartan y se suman a
  `dropped_count` (se ve en el estado). Las entregadas y fallidas se borran a los 7 días.
- Un destino pausado no encola; lo que ya estaba en cola espera a que lo reactiven.

## Seguridad
- Secretos (valor del encabezado y secreto HMAC) cifrados con `secret_box` (propósito propio,
  como OIDC y SMTP). Nunca se devuelven: la API dice `has_header_value` / `has_hmac_secret`.
  Omitido: se conserva; `""`: se borra. Cambiar el host de la URL sin volver a cargar el valor del
  encabezado: 422 (el secreto solo va al host para el que se cargó, igual que MDM).
- **SSRF**: la URL tiene que ser `https://` (no hay en el código una excepción de desarrollo para
  las integraciones; MDM también exige https). No se siguen redirecciones (un 3xx es error).
  Timeout 10 s. Además, al enviar se resuelve el host y se rechazan direcciones loopback,
  link-local (incluye 169.254.169.254), multicast, sin especificar o reservadas, también para
  syslog. Las privadas (10/8, 192.168/16…) se permiten: el SIEM suele estar en la red interna.
- **Firma**: `X-NetLoom-Signature: t=<unix>,v1=<hex>` con
  `HMAC-SHA256(secreto, "<t>.<cuerpo>")`, estilo Stripe: el receptor verifica y rechaza firmas
  viejas.
- Auditoría: `siem.destination_created|updated|deleted|tested`, sin secretos (solo
  `"header_value": "changed"`).

## API (superadmin, `/api/system/event-export`)
`GET/POST /destinations`, `PUT/DELETE /destinations/{id}`, `POST /destinations/{id}/test`
(manda en el momento un evento `siem.test`, no pasa por la cola; 200 con `{ok, error}`),
`GET /destinations/{id}/status` (`last_success_at`, `last_error`, `last_error_at`, `queued`,
`failed`, `dropped`).

## Cómo
- Tablas `event_export_destinations` y `event_export_outbox` (índices por destino+estado+próximo
  intento y por estado+creación). Migración `51e400000001` sobre `9057e0c40001`.
- `app/services/event_export_service.py` (filtros, formato, encolar, worker),
  `app/services/event_export_transport.py` (webhook, syslog, chequeo de direcciones),
  `app/routers/event_export.py`; `watch_event_export` en `main.py`.
- Panel: `pages/siem/SiemPage.tsx`, `api/event-export.ts`, sección i18n `siem`.
- docs/SIEM.md con el esquema, ejemplos y verificación de la firma.

## Fuera de alcance
Conectores con formato propio por proveedor (Splunk HEC con `{"event":…}`, Sentinel), exportar
logs de flujo, reenviar eventos viejos (solo se exporta lo que pasa después de crear el destino),
destinos por organización.
