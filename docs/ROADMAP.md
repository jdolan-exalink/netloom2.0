# NetLoom — Roadmap

Actualizado: 2026-12-14 · Versión actual: **2.1.0** · Historial completo en [CHANGELOG.md](../CHANGELOG.md).

## Qué trajo NetLoom 2.x

| Versión | Qué hay |
|---|---|
| 2.0 | API de clientes solo por HTTPS 7772 con certificado autofirmado y huella fijada; interfaz nueva (es/en); mapa automático; matriz de accesos; mesh MVP con fallback por el hub y agente Linux; revisiones por equipo con confirmación; sincronización de túneles en MikroTik y OPNsense |
| 2.1 | Reglas por puerto y protocolo; claves de alta para equipos sin persona; claves WireGuard generadas en el equipo y rotación; firewall local del agente para el mesh; STUN (UDP 3478/3479) y relay WireGuard sobre TLS (TCP 7773); DNS interno y salida a internet por un sitio; métricas Prometheus y alertas; tokens de API y `netloomctl`; roles, verificación en dos pasos y SSO (OIDC) en el panel; agentes Windows y macOS (solo hub); PostgreSQL y HA activo/pasivo; varias redes VPN (wg1, wg2…); organizaciones (multitenant); backups automáticos verificados; CI en cada PR |
| Sin publicar | Versión única de producto: el hub informa su versión y la mínima de cliente; cada latido guarda la versión del cliente; aprobación de equipos (equipos nuevos y claves nuevas esperan a un admin); SSO desde las apps (servidor); postura del dispositivo con cuarentena (servidor); failover de rutas a un sitio de respaldo; split DNS por dominio y grupo; sincronización con Active Directory; logs de flujo en el hub; protección post-cuántica (clave precompartida por TLS híbrido); integración MDM/EDR (Intune, CrowdStrike, SentinelOne y webhook) en la postura; provider de Terraform |

Todo lo que estaba pendiente en el roadmap de la 2.0 preview (puertos por regla, CI, claves fuera
de la base, NAT simétrico con STUN y relay, roles/MFA/SSO, métricas, multitenancy, HA, PostgreSQL)
ya está en 2.1. Lo que falta probar en equipos reales está en [PROBAR-2.1.md](PROBAR-2.1.md).

## Cliente de escritorio

El cliente ([netloom2.0-client](https://github.com/jdolan-exalink/netloom2.0-client)) va en 2.1.0
y comparte MAYOR.MENOR con el servidor. Todavía no usa todo lo de 2.1: refresh tokens, claves de
alta, rotación de claves, STUN y relay TCP del lado del cliente, y redes extra.

## Próximo: NetLoom 3

Propuesta de paridad con NetBird / Netmaker: [diseño](superpowers/specs/2026-12-15-maqueta-paridad-netbird-design.md)
y [maqueta navegable](https://claude.ai/artifact/MbrvN4YUsXjdAnBVyaSuCd) (privada). Va en tres fases:

- **Fase 1 · pantallas (hecha, sin publicar)**: navegación por tareas; páginas propias de claves
  de alta, postura, DNS e integraciones; el alta espera en vivo a que el equipo se conecte.
- **Fase 2 · backend y pantallas**: postura por regla, vencimiento de sesión, invitaciones por
  email, métricas por equipo, envío de eventos a un SIEM, postura por ubicación/proceso/red,
  destinos por dominio.
- **Fase 3 · producto**: lo de abajo.

- **Cliente Android**.
- **Mesh completo en los clientes**: STUN y relay TCP 7773 en las apps, no solo en el agente Linux.
- **SSO en las apps**: el servidor ya lo ofrece (sin publicar); falta el botón en las apps.
- **Postura del dispositivo en las apps**: la app de Windows ya la informa (2.1.1), con nombre y número de serie para el MDM/EDR. Faltan las demás plataformas.
- **Clientes macOS, Linux e iOS** (además de Windows y Android).
- **Sincronización de directorio con Google Workspace**; la de Active Directory y el aprovisionamiento SCIM (Entra ID, Okta, JumpCloud…) están hechos (sin publicar).
- **Logs de flujo del tráfico mesh**: los del hub están hechos (sin publicar, [FLOW-LOGS.md](FLOW-LOGS.md)); el tráfico directo entre equipos lo tienen que reportar las apps.
- **SSH por la red** (acceso SSH con la identidad de NetLoom): necesita un agente en cada equipo.

## Riesgos y decisiones abiertas

- Licencia: AGPL-3.0-only (decidido 2026-12-01). La 1.x se publicó como MIT.
- Las metas del PRD original (10 Gbps, 100.000 dispositivos, 99,99 %) siguen fuera del alcance de 2.x.
