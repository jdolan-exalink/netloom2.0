# NetLoom 2.0 — Roadmap

Fecha: 2026-12-01 · Base: código de wg-lan 1.1.1 (FastAPI + SQLite + React) · Referencia de alcance: PRD "NetLoom 2.0" del 2026-11-27.

El PRD describe un producto final en Rust con mesh P2P, multitenancy y HA. Esta versión parte del NetLoom actual y avanza por etapas que se pueden instalar y probar. El orden prioriza lo que hoy usan los clientes: claridad, seguridad del acceso y operación.

## Hecho (versión 2.0 preview)

| Área | Qué hay |
|---|---|
| Seguridad | API de clientes solo por HTTPS 7772 con certificado autofirmado (SAN con el endpoint); 7771 HTTP opcional para migrar clientes 1.x |
| Instalación | Migraciones que corren en una instalación nueva; columna AD faltante; stats de conexiones sin error 500 |
| Interfaz | Estética OpenVMS (temas Dracula —por defecto— y Claro, Manrope), riel de 7 secciones, español + inglés, fuentes e íconos locales |
| Equipos | Lista estilo NetBird, filtros, detalle con 3 estados (conectado / túnel / configuración), a qué llega cada equipo |
| Mapa | Mapa automático (React Flow + dagre) desde `/api/topology`, resaltado por grupo, enlaces mesh, sin inventar estados |
| Accesos | Matriz grupo × red con borrador, revisión en lenguaje simple y aplicación atómica; "Probar un acceso" |
| Mesh (MVP) | Enlaces WireGuard directos entre equipos con fallback por el hub, coordinados por el servidor; agente Linux de referencia (`agent/`); interruptor en Ajustes; enlaces en el mapa |
| Puertos | API de clientes 7772/7771 configurables desde Ajustes en caliente; 7771 (sin cifrar) con advertencia y apagado por defecto |
| Sincronización | Despliegue del túnel por SSH en MikroTik y OPNsense, detección de rutas faltantes/sobrantes y sincronización manual o automática; vista de qué equipos y routers tienen la revisión actual ([detalle](SINCRONIZACION-ROUTERS.md)) |

## Pendiente al cierre de la 2.0 preview (2026-12-01)

Resumen de todo lo que falta, en orden de prioridad. Detalle de cada punto más abajo.

| # | Pendiente | Dónde se detalla |
|---|---|---|
| 1 | **Agente mesh en las apps** Windows y móvil (hoy solo hay agente Linux de referencia) | 3.x · contrato en `docs/superpowers/specs/2026-12-01-mesh-design.md` |
| 2 | **NAT simétrico**: STUN propio y relay de paquetes cifrados por TLS/443 para cuando no hay camino directo ni UDP | 3.x |
| 3 | **Reglas por puerto/protocolo** en la matriz de Accesos y también en el mesh (firewall local del agente) | 2.1 #1, 3.x |
| 4 | **Mapa a escala**: no correr el compilador por equipo en cada consulta (objetivo < 300 ms con 500 equipos) | 2.1 #2 |
| 5 | **Rediseño fino** de Sitios, Personas, Registros y Ajustes (hoy estilo nuevo con estructura 1.x) | 2.1 #3 |
| 6 | **Asistentes de alta** (usuario remoto, sitio) con el estilo nuevo | 2.1 #4 |
| 7 | **CI** en GitHub Actions (pytest, vitest, build, imagen Docker) | 2.1 #5 |
| 8 | **Claves privadas fuera de la base**: que los equipos administrados generen su clave | 2.1 #6 |
| 9 | **Pruebas reales**: clientes Windows/Android por 7772 (HTTPS, huella del certificado), un sitio MikroTik y uno OPNsense reales, una copia de la base de producción, AD y backup/restore | Al final de las features, según lo pedido |

Conocido y menor: deshacer (downgrade) algunas migraciones viejas puede fallar en bases muy antiguas; el despliegue en Proxmox LXC necesita `ip_forward=1` en el host.

## Próximo (2.1) — terminar lo empezado

1. **Reglas por puerto y protocolo** en la matriz ("Algunos puertos": TCP/UDP/ICMP, puertos y rangos). Requiere modelo nuevo y reglas `iptables` en NETLOOM-FWD. Tests de matriz allow/deny por puerto.
2. **Rendimiento del mapa**: precalcular entradas del compilador una vez por pedido (hoy corre por equipo); objetivo < 300 ms con 500 equipos.
3. **Rediseño fino de páginas 1.x** (Sitios, Personas, Registros, Ajustes): tablas estilo NetBird y panel lateral como en Equipos; Ajustes dividido en secciones.
4. **Asistentes de alta** (usuario remoto, sitio) con el estilo nuevo y QR/MikroTik dentro del detalle.
5. **CI en GitHub Actions**: pytest + vitest + build en cada PR (Linux), imagen Docker publicada.
6. **Claves privadas**: dejar de guardar en la base la clave privada de equipos administrados (generación en el cliente), como pide el PRD.

## Después (2.2) — empresa

- **DNS** por equipo/grupo: Disabled / Split / Managed, compatible con AD (PRD F6).
- **SSO (OIDC) y MFA** (TOTP/passkeys); AD sigue como ingreso directo (PRD F7).
- **Roles**: administrador, operador, solo lectura, helpdesk; auditoría por acción.
- **Revocación con TTL** y estado firmado de la configuración por revisión (PRD §6).
- **Observabilidad**: métricas Prometheus, exportación a SIEM, alertas (gateway caído, cambios sin aplicar).

## Más adelante (3.x) — plataforma del PRD

- **Multitenancy / MSP** con aislamiento real (organizaciones, redes superpuestas con namespaces/VRF).
- **Mesh completo**: agente para Windows/macOS/móvil con el contrato de `docs/superpowers/specs/2026-12-01-mesh-design.md`, NAT simétrico (STUN propio / relay TLS-443), firewall local por puerto en el agente.
- **Alta disponibilidad** del plano de control, gateways y relays redundantes; PostgreSQL.
- **Apps móviles**, postura del dispositivo, SSH con identidad, acceso temporal (JIT).
- **Migración** asistida desde 1.x (importador con dry-run y comparación de accesos efectivos).

## Riesgos y decisiones abiertas

- Licencia: AGPL-3.0-only (decidido 2026-12-01). La 1.x se publicó como MIT.
- Reescritura en Rust del PRD vs. evolución del código Python actual: decidir antes de 3.x con un prototipo de agente.
- Las metas del PRD (10 Gbps, 100.000 dispositivos, 99,99 %) aplican a 3.x, no a esta base.
