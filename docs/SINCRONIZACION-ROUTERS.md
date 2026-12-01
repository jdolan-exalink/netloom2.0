# Despliegue y sincronización por SSH (MikroTik y OPNsense)

NetLoom puede crear el túnel WireGuard de un **sitio** directamente en su router y, después, mantener al día sus redes y rutas cada vez que cambian las redes o los accesos. La pantalla está en **Sitios › Sincronización**, que además muestra qué equipos y apps tienen la configuración actual.

## Cómo se usa

1. Creá el sitio como siempre (Equipos › Nuevo sitio) con sus redes LAN.
2. En **Sitios › Sincronización**, en la fila del sitio, **Gestionar por SSH**: equipo (MikroTik u OPNsense), dirección y puerto SSH, usuario, contraseña o clave privada, y nombre de la interfaz/instancia (por defecto `netloom`).
3. **Guardar y probar**: NetLoom se conecta, identifica el equipo y guarda la huella SSH (la próxima vez, si la huella cambia, no envía la credencial y avisa).
4. **Desplegar**: muestra los cambios exactos y, al confirmar, los aplica. Las claves se muestran ocultas.
5. Cuando cambian redes o accesos, el sitio aparece **Desactualizado**. **Comprobar** lee el router y lista lo que falta o sobra; **Sincronizar** aplica sólo esas diferencias. Con **Sincronizar automáticamente** activado, NetLoom lo hace solo (cada `NETLOOM_CONFIG_SYNC_INTERVAL` segundos, mínimo 30) una vez que el túnel fue desplegado.

Despliegue inicial siempre es una acción explícita. Nada se borra del router al dejar de gestionarlo.

## MikroTik (RouterOS 7)

- Usuario con permisos `write` (o `full`) y SSH habilitado (`/ip service`).
- Crea, si faltan: interfaz WireGuard, dirección del túnel, peer del servidor NetLoom, rutas hacia las redes de NetLoom y la membresía en la lista `LAN` (para que el firewall por defecto deje pasar el tráfico del túnel).
- Todo lo que crea lleva el comentario `netloom-<id>`, el mismo que usa el script manual de 1.x; las rutas sin etiqueta que ya apuntan a la interfaz se respetan.
- Si ya existe una interfaz con ese nombre y **otra** clave, no la toca: elegí otro nombre.

## OPNsense (24.1 o superior)

- Usuario `root` o uno con shell (`/bin/sh`), SSH habilitado (Sistema › Ajustes › Administración).
- Usa los modelos de WireGuard de OPNsense (los mismos que la interfaz web), crea la instancia y el peer `netloom_hub`, guarda en `config.xml` y recarga WireGuard con `configctl`.
- OPNsense instala las rutas de las redes permitidas del peer (si la instancia no tiene «Disable routes»).
- Falta un paso manual: una regla en **Firewall › Reglas › WireGuard** que permita el tráfico que llega del túnel. Opcionalmente, asignar la interfaz.

## Reglas

- En routers nunca se instala la ruta por defecto por el túnel, aunque el sitio esté en «túnel completo»: cortaría su propia salida a Internet.
- Las credenciales se guardan cifradas con una clave derivada de `NETLOOM_SECRET_KEY`. Si esa clave cambia, hay que volver a cargarlas.
- Cada despliegue, sincronización o error queda en Auditoría; las sincronizaciones automáticas, en Registros.

## Clientes

- **App NetLoom**: consulta `/api/v1/client/config/version` y aplica la revisión nueva sola; queda al día cuando confirma la revisión.
- **Manual** (archivo .conf o QR): aparece Desactualizado hasta que se vuelve a descargar y aplicar.

## API

| Método | Ruta | Qué hace |
|---|---|---|
| GET | `/api/sync/overview` | Estado de sincronización de equipos y routers |
| POST | `/api/sync/routers` | Sincroniza todos los routers desplegados que están atrasados |
| GET/POST | `/api/routers` | Lista / registra un router para un sitio |
| PUT/DELETE | `/api/routers/{id}` | Edita / deja de gestionar |
| POST | `/api/routers/{id}/test` | Prueba SSH y guarda la huella |
| POST | `/api/routers/{id}/check` | Compara el router con lo esperado |
| GET | `/api/routers/{id}/preview?mode=sync\|deploy` | Cambios que se aplicarían |
| POST | `/api/routers/{id}/deploy` · `/sync` | Aplica |
| POST | `/api/routers/{id}/forget-host-key` | Olvida la huella SSH guardada |
