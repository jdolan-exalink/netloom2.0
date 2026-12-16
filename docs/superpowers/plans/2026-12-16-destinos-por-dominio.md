# Destinos por dominio Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans.

**Goal:** Recursos con destinos por dominio (exacto o comodín) que el hub resuelve y aplica.
**Architecture:** tabla `ip_group_domains`; un loop del líder resuelve los nombres exactos y
guarda las IP; `compile_access` las lee como `/32`; `dns_routes` manda los dominios al DNS del hub.
**Tech Stack:** FastAPI, SQLAlchemy, Alembic, React/TS, TanStack Query, react-i18next.
**Spec:** docs/superpowers/specs/2026-12-16-destinos-por-dominio-design.md

## Global Constraints
- Nunca resolver en un request ni en el compilador; los tests nunca salen a la red (resolución
  simulada).
- TTL acotado a [60 s, 1 h], 5 min por defecto; 32 IP por dominio; últimas IP buenas por 24 h.
- IPv6 se guarda y se muestra, no se aplica (firewall del hub solo IPv4).
- Comodines: solo DNS.
- Migración `d0a1e5000001` sobre `9057e0c40001`.

## Review Focus
1. Un nombre nunca llega a `iptables` ni a AllowedIPs (solo IP guardadas).
2. Deny hacia un recurso con dominio bloquea sus IP; postura por regla y multitenancy igual que IP.
3. Falla de resolución: conserva IP < 24 h, las vacía después y reaplica.
4. Recurso de otra organización: 404 en dominios y "Resolver ahora"; "probar un acceso" no ve
   dominios ajenos.
5. "Resolver ahora" limitado y sin resolver dentro del request.

### Task 1: Modelo, validación y migración
- [ ] Tests: validación (IDNA, comodín, esquema/ruta/puerto, IP, largo); migración up/down y
  esquema igual a los modelos.
- [ ] `IpGroupDomain`, esquemas, migración. Commit.

### Task 2: Resolución
- [ ] Tests: cliente DNS (armar consulta, leer respuesta con CNAME y compresión, NXDOMAIN);
  `run_due` con resolutor simulado: TTL acotado, tope 32, error guardado, IP conservadas < 24 h y
  vaciadas después, reaplica solo si cambió el conjunto, reglas de reenvío de la organización,
  comodines nunca se resuelven.
- [ ] `domain_service`, loop `watch_domains` en `main.py` (solo líder). Commit.

### Task 3: Compilador, firewall, AllowedIPs y DNS de los equipos
- [ ] Tests: allow/deny/puertos con IP de dominio; IPv6 no aparece; reglas de iptables;
  AllowedIPs con `/32` fuera de las redes; `dns_routes` con el hub (comodín → dominio base; DNS
  apagado → nada; sin acceso → nada).
- [ ] Implementar. Commit.

### Task 4: API y "probar un acceso"
- [ ] Tests: alta/baja de dominios (auditoría, duplicado, otra organización 404), creación del
  recurso con dominios, respuesta con IP/hora/error, "Resolver ahora" (202, 429), `/access/check`
  con dominio (permitido, sin resolver, comodín, desconocido).
- [ ] Implementar. Commit.

### Task 5: Panel
- [ ] Tests (Vitest): elegir "Dominio" y agregarlo; ver IP resueltas, hora y error; comodín
  "solo DNS"; "Resolver ahora"; probar un acceso con dominio.
- [ ] i18n es/en. tsc, vitest, build. Commit.

### Task 6: Documentación
- [ ] docs/DESTINOS-DOMINIO.md, CLIENT_API (`dns_routes`), README, CHANGELOG (Unreleased,
  migración). Commit.
