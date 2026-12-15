# Failover de rutas entre sitios — diseño

## Por qué
Hoy cada red (Planta = 10.10.10.0/24) la publica un solo sitio. Si ese sitio se cae, nadie llega
a la red aunque haya otro sitio conectado a la misma LAN. NetBird lo da gratis; es el punto 2 de
la comparativa (aprobado por el usuario el 2026-12-15: "dale con todo").

## Qué ve el administrador
- En la ficha de la red, pestaña Gateway: **Sitio de respaldo** (lista de sitios de la misma
  organización, distinto del principal; "Ninguno" por defecto). Solo cuando el gateway es un sitio
  (no el servidor ni una IP de siguiente salto).
- Mientras la red usa el respaldo: aviso "Usando el sitio de respaldo «X» desde hh:mm porque «Y»
  no tiene conexión", insignia "En respaldo" en la lista de redes, alerta `route_failover:{id}`
  (warning) y auditoría `network.failover` / `network.failback`.

## Reglas
- **Pasa al respaldo** cuando el sitio principal no tiene handshake de WireGuard hace más de
  180 s (o está deshabilitado/revocado) **y** el respaldo sí tiene handshake reciente (< 180 s). Si
  los dos están caídos no se mueve nada.
- **Vuelve al principal** cuando el principal tiene handshake reciente durante 5 minutos seguidos
  (evita ir y volver). Si el respaldo se cae y el principal volvió, vuelve en el acto.
- Lo evalúa el líder (bucle de alertas, cada `alert_interval` = 60 s): el corte se nota en 3–4
  minutos.
- Un solo respaldo por red. Sin balanceo de carga.
- Los dos sitios tienen que llegar a la misma LAN con la misma IP; NetLoom no lo puede verificar
  (se aclara en el panel).

## Cómo (decisión del implementador)
- WireGuard no admite la misma subred en dos peers del hub, así que solo el sitio activo la
  publica. **`networks.peer_id` sigue siendo el gateway activo** (lo usan ~90 lugares: rutas,
  mesh, topología, firewall); el failover lo cambia y recalcula `remote_subnets` de los dos sitios
  (`_sync_owned_subnets`), aplica WireGuard (`wg_service.apply_config`) y permisos/revisiones
  (`sync_service.apply_permission_changes`). Así las apps y el mesh reciben la configuración nueva.
- Columnas nuevas en `networks`: `backup_peer_id` (FK peers, SET NULL), `failover_from_peer_id`
  (el principal mientras se usa el respaldo; NULL = en el principal), `failover_at`,
  `primary_up_since` (desde cuándo el principal volvió, para los 5 min).
- Si el admin cambia el gateway mientras está en respaldo, se toma como nuevo principal y se borra
  el estado de failover. El respaldo no puede ser igual al principal (422) y tiene que ser un
  sitio (branch_office) de la organización de la red.

## Fuera de alcance
Varios respaldos, prioridades, balanceo, chequeo de la LAN (solo se mira el túnel).

## Enfoques descartados
- Calcular el gateway activo al vuelo en cada lugar que usa `peer_id`: ~90 lugares a tocar.
- Publicar la subred en los dos sitios a la vez: WireGuard no lo permite en un mismo hub.
