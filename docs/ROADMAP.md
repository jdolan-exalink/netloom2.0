# NetLoom 2.0 — Roadmap

Fecha: 2026-12-01 · Base: código de wg-lan 1.1.1 (FastAPI + SQLite + React) · Referencia de alcance: PRD "NetLoom 2.0" del 2026-11-27.

El PRD describe un producto final en Rust con mesh P2P, multitenancy y HA. Esta versión parte del NetLoom actual y avanza por etapas que se pueden instalar y probar. El orden prioriza lo que hoy usan los clientes: claridad, seguridad del acceso y operación.

## Hecho (versión 2.0 preview)

| Área | Qué hay |
|---|---|
| Seguridad | API de clientes solo por HTTPS 7772 con certificado autofirmado (SAN con el endpoint); 7771 HTTP opcional para migrar clientes 1.x |
| Instalación | Migraciones que corren en una instalación nueva; columna AD faltante; stats de conexiones sin error 500 |
| Interfaz | Estética OpenVMS (Ristretto / Dracula / Claro, Manrope), riel de 7 secciones, español + inglés, fuentes e íconos locales |
| Equipos | Lista estilo NetBird, filtros, detalle con 3 estados (conectado / túnel / configuración), a qué llega cada equipo |
| Mapa | Mapa automático (React Flow + ELK) desde `/api/topology`, resaltado por grupo, sin inventar estados |
| Accesos | Matriz grupo × red con borrador, revisión en lenguaje simple y aplicación atómica; "Probar un acceso" |
| Mesh (MVP) | Enlaces WireGuard directos entre equipos con fallback por el hub, coordinados por el servidor; agente Linux de referencia (`agent/`); interruptor en Ajustes; enlaces en el mapa |
| Puertos | API de clientes 7772/7771 configurables desde Ajustes en caliente; 7771 (sin cifrar) con advertencia y apagado por defecto |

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

- Licencia y visibilidad del repo (hoy público, sin licencia declarada).
- Reescritura en Rust del PRD vs. evolución del código Python actual: decidir antes de 3.x con un prototipo de agente.
- Las metas del PRD (10 Gbps, 100.000 dispositivos, 99,99 %) aplican a 3.x, no a esta base.
