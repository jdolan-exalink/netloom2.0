# Métricas por equipo — diseño

## Por qué
NetLoom muestra si un equipo está conectado ahora y los contadores de `wg show` (en `/metrics`
y en el panel), pero no guarda historia: no hay forma de ver cuánto tráfico hizo un equipo ayer
ni cuándo estuvo conectado. NetBird y Netmaker muestran tráfico e historial de conexión por
equipo. Esto lo agrega.

## Qué ve el administrador
- **Detalle del equipo → Resumen**, tarjeta **Tráfico**: selector de rango (1 h, 24 h, 7 días,
  30 días), un gráfico de subida y bajada en el tiempo y, debajo, una franja con los períodos en
  que estuvo conectado. Totales del rango (subida, bajada, % del tiempo conectado) y "Última
  conexión" (ahora, hace X o nunca).
- Subida = lo que el hub recibió del equipo (`rx` de WireGuard en el hub); bajada = lo que el hub
  le mandó (`tx`). En la API se llaman `rx`/`tx`, como en `/metrics`.
- La lista de equipos (`GET /api/peers`) suma `rx_24h`/`tx_24h` (sin columna nueva en la tabla
  por ahora: quedan para filtros y la API).

## Muestras
- **Tarea periódica nueva** (`watch_peer_metrics`), solo en el líder de HA, como las demás.
  No había ningún sondeo que guardara contadores (`sync_peer_status_logs` existe pero nadie lo
  llama). Intervalo `NETLOOM_PEER_METRICS_INTERVAL`, 60 s por defecto (mínimo 10).
- Cada vuelta lee `wg show <iface> dump` (wg0 y las redes VPN extra, `get_peer_statuses`) y, por
  cada equipo que aparece (no el del sistema), calcula los deltas contra la vuelta anterior.
- **Contadores y reinicios**: la base (clave pública, rx, tx de la vuelta anterior) vive en memoria
  del proceso, por equipo.
  - Primera vez que se ve un equipo (arranque del proceso, recién creado, o el líder cambió de
    nodo): delta 0, solo fija la base.
  - Cambió la clave pública (regenerar claves, rotación del cliente): delta 0 y nueva base.
  - Algún delta negativo (WireGuard se reinició, el contenedor se reinició): delta 0 en las dos
    direcciones y nueva base.
  - Al perder el liderazgo se olvida la base: otro hub tiene otros contadores.
  - Consecuencia aceptada: se pierde el tráfico de una vuelta en cada reinicio, y un reinicio de
    WireGuard seguido de más tráfico que el contador anterior dentro del mismo minuto no se
    detecta (cuenta de menos). No se guardan los contadores en la base para no mezclar contadores
    de dos hubs en HA.
- **Conectado** = handshake hace menos de `ONLINE_THRESHOLD_SECONDS` (180 s), el mismo criterio
  de todo el panel (`PeerStatus.is_online`).
- **Solo se guardan filas con algo**: conectado o con tráfico. Un equipo desconectado no escribe
  nada; la ausencia de muestras cuenta como desconectado. Así un servidor con cientos de equipos
  apagados no llena SQLite. El costo: si la tarea no corrió (hub apagado), ese tiempo se ve como
  desconectado.
- Inserción en lote (`executemany`), una transacción por vuelta.

## Datos
- `peer_metric_samples`: `id`, `peer_id` (FK a `peers`, `ON DELETE CASCADE`), `ts` (UTC naive,
  como el resto), `rx_bytes`, `tx_bytes` (BigInteger), `connected` (bool). Índices `(peer_id, ts)`
  y `(ts)` (retención y agregados horarios).
- `peer_metric_hourly`: PK `(peer_id, hour)`, `rx_bytes`, `tx_bytes`, `connected_samples`,
  `samples`. Índice `(hour)` (retención y lista de equipos).
- Sin `org_id`: el alcance por organización sale del equipo (como `PeerResponse`); al mover un
  equipo de organización, su historia va con él. Borrar el equipo borra su historia (cascade).
- **Agregados por hora**: en cada vuelta se recalculan las horas desde la última agregada (que
  puede estar incompleta) hasta la actual: borrar e insertar desde las muestras crudas, en la
  misma transacción. La hora actual queda siempre al día, por eso 7/30 días y la lista de equipos
  salen solo de los agregados. Si el proceso estuvo parado más de 48 h, se agrega solo lo que
  queda en crudo.
- **Retención**: crudas 48 h, por hora 30 días. La limpieza corre una vez por hora dentro de la
  misma tarea (DELETE por índice de tiempo).
- Migración `3e7c1c5a0001` (después de `9057e0c40001`), SQLite y PostgreSQL.

## API
- `GET /api/peers/{id}/metrics?range=1h|24h|7d|30d` (admin, por organización como el resto de
  `/api/peers`; 404 si es de otra organización, 422 con un rango desconocido). Respuesta:
  `{range, bucket_seconds, sample_interval, buckets: [{ts, rx, tx, connected_ratio}], totals:
  {rx, tx, connected_ratio}, last_handshake, last_connected_at}`.
  - 1 h: 60 baldes de 1 min (crudas). 24 h: 48 de 30 min (crudas). 7 d: 28 de 6 h (por hora).
    30 d: 30 de 1 día (por hora). Baldes alineados a múltiplos de su tamaño en UTC; el último es
    el actual, incompleto.
  - `connected_ratio` = muestras conectadas × intervalo / segundos transcurridos del balde
    (tope 1). `null` en los baldes anteriores a la primera muestra guardada en el servidor o al
    alta del equipo: "sin datos", no "desconectado".
  - `last_handshake`: el de WireGuard ahora (epoch, 0 = nunca o fuera de la vista). 
    `last_connected_at`: la última muestra conectada guardada (o la última hora con conexión).
- `GET /api/peers` suma `rx_24h`/`tx_24h`: una sola consulta agrupada sobre `peer_metric_hourly`
  (las 24 horas que empiezan en la hora actual − 23), barata por el índice de `hour`.

## Prometheus
`/metrics` ya expone series por equipo (`netloom_peer_receive_bytes_total`,
`netloom_peer_transmit_bytes_total`, `netloom_peer_last_handshake_timestamp_seconds` con
`peer` e `id`). Son los contadores crudos: Prometheus calcula `rate()` e historia por su cuenta.
No se agregan series nuevas: exportar los agregados duplicaría esa cardinalidad sin dar nada nuevo.

## Panel
- `DeviceTraffic` (archivo propio) dentro de la pestaña Resumen del detalle. Gráfico con
  `recharts` (ya lo usa el tablero, no suma dependencias): áreas de subida y bajada. La franja de
  conexión es una fila de bloques (uno por balde, opacidad según `connected_ratio`, gris sin datos).
- Strings en `sections/{es,en}/traffic.json` (clave `traffic`).

## Fuera de alcance
- Columna de tráfico en la tabla de equipos, alertas por consumo, exportar a CSV.
- Historia por equipo en Prometheus (ver arriba).

## Correcciones de la revisión
- Las bases de los contadores se guardan solo después del commit; si un equipo se borró en medio
  de la vuelta (falla la FK), se descartan sus filas y se reintenta una vez. Igual en el agregado.
- El agregado horario solo recalcula desde la hora de la vuelta anterior (o, al arrancar, la más
  nueva guardada que no esté en el futuro) y nunca una hora con muestras crudas ya purgadas en
  parte (la más vieja completa es `_hour(ahora − 48 h) + 1 h`).
- 7 y 30 días se alinean al huso del navegador (`tz`, IANA; UTC si falta o no existe).
- 1 h y 24 h: baldes nunca más cortos que el intervalo; las vueltas caen en múltiplos del reloj;
  el balde actual queda en `null` hasta que llega su muestra.
- `rx_24h`/`tx_24h` filtran por los equipos de la lista (PK `(peer_id, hour)`).
- HA: muestrea el líder con su propio WireGuard; si no informa ningún peer no se escribe nada
  (y queda en el log). Ver docs/POSTGRES-HA.md.
