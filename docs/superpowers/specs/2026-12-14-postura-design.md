# Postura del dispositivo — diseño

Fecha: 2026-12-14 · Estado: aprobado ("dale vamos por ahí")

## Para qué

Que una compu que no cumple lo mínimo de seguridad (SO viejo, disco sin cifrar, antivirus o
firewall apagado) no entre a toda la red aunque la persona tenga usuario y clave válidos.

## Decisiones de la conversación

- Ante un equipo que no cumple: **cuarentena** — solo llega a las redes marcadas "de
  remediación" (si no hay, a nada) — cuando el modo es **"Exigir"**. Modo de entrada:
  **"Solo avisar"** (marca y alerta, no corta nada).
- Requisitos con interruptor cada uno: versión mínima de SO por plataforma, disco cifrado,
  antivirus activo y actualizado, firewall del sistema prendido.
- Cliente viejo que no informa: con "Exigir" cuenta como que no cumple. Sin informe en 24 h:
  "sin dato".
- Solo para equipos de personas (`roadwarrior`); sitios y routers quedan afuera. Cada equipo se
  puede eximir a mano.
- El equipo vuelve a tener acceso cuando vuelve a cumplir (siguiente latido).
- Este repo hace el servidor, el panel y el contrato; las apps juntan los datos.

## No objetivos

- Verificación independiente del equipo (MDM: Intune, Jamf…). El equipo informa sobre sí mismo:
  sirve contra el descuido, no contra un cliente modificado. Se dice en el panel y en la doc.
- Requisitos distintos por organización o por grupo (por ahora son del servidor, como la
  aprobación de equipos).
- Chequeos de procesos, geolocalización o certificados.

## Anti-objetivos

- Que la cuarentena dependa de la app: la corta el firewall del hub, también con el firewall
  general apagado, y el mesh (los enlaces directos no pasan por el hub).
- Que prender la función deje afuera a todos de golpe sin aviso: el modo de entrada es "Solo
  avisar", y el panel muestra cuántos equipos quedarían en cuarentena antes de pasar a "Exigir".

## Enfoques

1. **Informe en el latido + evaluación en el hub (elegido).** La app agrega `posture` a
   `POST /status`; el hub evalúa, guarda el resultado en el equipo y, si cambia, recompila
   firewall, rutas y mesh. Simple, sin servicios nuevos.
2. Endpoint propio `POST /posture` con su frecuencia: más limpio pero duplica el latido y su
   auditoría; el latido ya corre cada pocos segundos.
3. Integración MDM (preguntar a Intune/Jamf por el equipo): verificación real, pero es otro
   proyecto (credenciales por proveedor, mapeo de equipos). Queda para después.

## Cómo funciona

**Informe (app → hub).** En `POST /status`, opcional:

```json
"posture": {"os": "windows", "os_version": "10.0.22631", "disk_encrypted": true,
            "antivirus_enabled": true, "antivirus_up_to_date": true, "firewall_enabled": true}
```

`os` en `windows|macos|linux|android|ios`. Cada dato puede faltar o venir `null`: "sin dato".

**Evaluación.** Por cada requisito prendido, falla si el dato es `false` o falta ("sin dato" se
distingue en el mensaje). Versión mínima: comparación numérica por partes (`10.0.22631` ≥
`10.0.19045`); una plataforma sin mínimo pasa. Estado del equipo: `ok`, `failing` (con la lista
de fallas), `unknown` (nunca informó o hace más de 24 h). Eximidos y equipos que no son de
personas: no se evalúan.

**Cuarentena** = modo "Exigir" + estado `failing` o `unknown` + no eximido + equipo de persona.
Efectos:
- Acceso (policy compiler): solo las redes de remediación de su organización. Eso alimenta las
  reglas del hub con el firewall prendido y las rutas que recibe la app.
- Con el firewall general apagado: reglas propias para la IP de ese equipo (aceptar remediación,
  descartar el resto) antes del ACCEPT general.
- Mesh: sin enlaces directos con nadie, en los dos sentidos.
- Conexiones ya abiertas a destinos que pierde: se cortan (el mismo mecanismo que al quitar un
  permiso).

**Cambios de estado** (incluye pasar a `unknown` por vencimiento): auditoría
`device.posture_changed`, nueva revisión de configuración para el equipo, firewall y mesh
reaplicados. Alerta `device_posture:{id}` (con webhook) mientras no cumpla, en los dos modos.

**App.** `/config` devuelve `posture: {"status", "quarantined", "failures": [{"check", "message"}]}`
para mostrarle a la persona qué arreglar.

**Panel.**
- Ajustes → Servidor → "Seguridad del equipo": modo (Solo avisar / Exigir), requisitos, versión
  mínima por plataforma, cuántos equipos no cumplen hoy, y la advertencia de que el equipo
  informa sobre sí mismo.
- Redes: casilla "Red de remediación".
- Equipos: insignia "No cumple" / "Sin datos de seguridad" / "En cuarentena", filtro "No
  cumple", y en el detalle el último informe, las fallas y "Eximir de los requisitos".

## Lo que queda al builder

Nombres de columnas y de la migración, el texto exacto de los mensajes de falla, cómo se
dispara el vencimiento de 24 h (barrido periódico existente o al evaluar), y el layout de las
pantallas dentro del estilo actual.
