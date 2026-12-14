# NetLoom 2.1 — qué hay de nuevo y cómo probarlo

Versión 2.1.0 (PRs #25 a #38). Lo que no dependía de equipos reales está cubierto por tests
(SQLite y PostgreSQL) y CI. Esta lista es para validar en el mundo real lo que los tests sólo simulan.

## Novedades

| Área | Qué cambia | Doc |
|---|---|---|
| Interfaz | Ajustes en subpáginas, búsqueda Ctrl/⌘K, página por equipo (`/peers/:id`), acciones en lote, vista celular | — |
| NAT traversal | STUN (UDP 3478/3479), mesh según tipo de NAT, relay WireGuard sobre TLS (TCP 7773) | `CLIENT_API.md` |
| Gateways y DNS | DNS interno `<equipo>.<dominio>`, salida a internet por un sitio | — |
| Observabilidad | `/metrics` Prometheus, alertas con campana y webhook, checklist de primeros pasos, diff en auditoría | `README.md` |
| Automatización | Tokens de API y CLI `netloomctl` | `docs/CLI.md` |
| Seguridad | Roles (admin, operador, solo lectura), verificación en dos pasos, SSO OpenID Connect | — |
| Agentes | Windows y macOS (sólo hub) con instaladores | `docs/AGENTS.md` |
| Base de datos | PostgreSQL, elección de líder, HA activo/pasivo, migración sin superusuario | `docs/POSTGRES-HA.md` |
| Multi-red | Redes VPN extra aisladas (wg1, wg2…) con DNS, relay y alertas propias | `docs/MULTI-NETWORK.md` |
| Organizaciones | Multitenant con superadmin, logins AD/SSO por organización, mover usuarios y equipos | `docs/MULTITENANT.md` |
| Backups | Backup automático diario verificado con rotación, `scripts/verify_backup.py` | `docs/BACKUPS.md` |

## Puertos nuevos

- UDP 3478 y 3479 (STUN), TCP 7773 (relay TLS).
- UDP 51821 en adelante: uno por cada red VPN extra que crees.
- DNS (UDP 53) sólo en las IPs de túnel del hub, nunca en interfaces públicas.

## Checklist de prueba real

Marcá cada punto; si algo falla, anotá la hora para buscarlo en `docker compose logs netloom`.

### Básico
- [ ] Entrar al panel, Ctrl K busca equipos y usuarios.
- [ ] Ajustes › Backup muestra el último backup automático (corre ~1 minuto después de arrancar).
- [ ] La campana no muestra un `wg_down` falso.

### Seguridad
- [ ] Activar la verificación en dos pasos en tu usuario, salir y volver a entrar con el código.
- [ ] Crear un usuario de panel con rol *Solo lectura*: ve todo, no puede cambiar nada.
- [ ] (Si usás SSO) Ajustes › SSO con Google/Entra/Keycloak, botón *Probar* y login real.

### Redes VPN (multi-red)
- [ ] Crear una red en *Redes VPN* (ej. `10.60.0.0/24`), abrir su puerto UDP en el firewall.
- [ ] Crear un equipo en esa red, importar su config: conecta y hace ping a la IP del hub de esa red.
- [ ] Desde ese equipo **no** se llega a equipos de wg0 (red aislada).
- [ ] Con DNS interno prendido, el equipo resuelve `hub.<dominio>` y su propio nombre.

### NAT y relay
- [ ] Un agente detrás de una red sin UDP (4G con bloqueo, wifi corporativo) conecta por el relay
      (en el agente: log `relay`), tanto en wg0 como en una red extra.
- [ ] Dos agentes en redes distintas arman mesh directo (topología muestra el enlace P2P).

### Salida a internet
- [ ] Elegir un sitio como salida en *Gateways*; un equipo full-tunnel sale con la IP pública del sitio.
- [ ] Quitar la salida: vuelve a salir por el hub.

### Organizaciones
- [ ] Crear una organización, un admin para ella; ese admin sólo ve lo suyo y no ve Ajustes del sistema.
- [ ] Con el selector del encabezado (superadmin) cambiar de organización.
- [ ] Mover un usuario de prueba a otra organización y volverlo.

### Agentes de escritorio
- [ ] Windows: instalar con `install-windows.ps1` desde el diálogo de alta, conecta.
- [ ] macOS: instalar con `install-macos.sh`, conecta.

### Backups y restauración
- [ ] `docker compose exec netloom python /scripts/verify_backup.py /app/data/backups/<auto-...>.db`
      termina en *RESTORABLE*.
