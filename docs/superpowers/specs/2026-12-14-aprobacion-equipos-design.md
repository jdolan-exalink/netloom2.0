# Aprobación de equipos — diseño

Fecha: 2026-12-14 · Estado: aprobado

## Para qué

Que una contraseña filtrada no alcance para meter un equipo desconocido en la VPN. Hoy un login
desde cualquier computadora reemplaza la clave WireGuard del equipo de la persona y entra
directo; con la aprobación activa, un admin tiene que dar el visto bueno antes.

## Objetivos

- Ajuste global "Exigir aprobación de equipos" (`server_config.device_approval_required`),
  apagado por defecto: las instalaciones existentes no cambian.
- Con el ajuste activo, quedan **pendientes**:
  - el equipo que se crea en el primer login de una persona;
  - un login (`POST /client/login`) que trae una clave pública distinta de la actual del equipo
    (otra computadora).
- No piden aprobación: `POST /client/rotate-key` (el mismo equipo, con sesión válida), los
  equipos creados por el admin desde el panel, y las claves de alta marcadas "preaprobado"
  (opción por clave, activada por defecto).
- Un equipo pendiente no entra en WireGuard. La clave nueva queda guardada aparte
  (`peers.pending_public_key`); mientras tanto la clave vieja, si había, sigue funcionando.
- La respuesta del login y `/config` dicen `approval_status: "pending"` para que el cliente
  muestre "Esperando aprobación del administrador".
- Panel: filtro "Pendientes (N)" en Equipos con Aprobar y Rechazar (también en el detalle del
  equipo); contador en el menú. Solo admin y operador.
- Al aprobar: la clave pendiente pasa a ser la del equipo, el equipo se habilita, sube
  `config_revision` (el cliente se entera por `/config/version` o por el evento
  `config_changed` del PR #46) y se aplica WireGuard.
- Al rechazar: se descarta la clave pendiente. Si el equipo era nuevo (nunca tuvo clave
  aprobada) queda revocado.
- Alerta (in-app y webhook) cuando aparece un equipo pendiente. Todo queda en la auditoría:
  `device.approval_requested`, `device.approved`, `device.rejected`.

## No objetivos

- Aprobación por organización o por grupo (por ahora un solo ajuste global).
- Postura del dispositivo, ni aprobar a mano cada rotación de clave.
- Cambios en los clientes de escritorio y móvil (se documenta el contrato en `CLIENT_API.md`;
  los clientes se adaptan aparte).

## Anti-objetivos

- Que activar el ajuste deje sin VPN a equipos que ya funcionan: los equipos existentes cuentan
  como aprobados.
- Que un equipo pendiente reciba cualquier AllowedIPs o aparezca en el mesh.

## Enfoque

Considerados:

1. **Estado en el equipo + clave pendiente aparte** (elegido): `peers.approval_status`
   (`approved` | `pending`) y `peers.pending_public_key`. Rechazar es trivial y no corta a nadie.
   - Equipo nuevo pendiente: `approval_status="pending"` **y** `is_enabled=False`, así todos los
     caminos que ya excluyen equipos deshabilitados (WireGuard, compilador, mesh, DNS, relay,
     routers) lo excluyen sin tocarlos. El estado lo distingue de "apagado por el admin" y el
     botón de encender del panel no sirve para saltarse la aprobación (Aprobar es el camino).
   - Clave nueva de un equipo aprobado: queda en `pending_public_key`; el equipo sigue
     `approved` y con su clave vieja. La API informa `approval_status: "pending"` cuando hay
     clave pendiente.
2. Tabla aparte de solicitudes de alta: más flexible (historial de pedidos) pero duplica datos
   del equipo y complica el flujo de login.
3. Deshabilitar el equipo (`is_enabled=False`) como "pendiente": reutiliza lo que hay, pero
   corta la clave vieja al entrar desde otra computadora y mezcla "apagado por el admin" con
   "esperando".

## Lo que queda al implementador

- Nombres exactos de columnas y migración (head actual `b31c2d3e4f5a`; si #46 entra antes, el
  head será `c41d2e3f4a5b`).
- Dónde filtrar los pendientes: el criterio es que ningún camino a WireGuard, mesh, DNS interno
  ni routers vea un equipo pendiente ni una clave pendiente.
- Textos de la UI en es/en siguiendo las secciones de i18n existentes.
