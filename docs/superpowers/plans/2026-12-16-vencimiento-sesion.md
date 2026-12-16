# Vencimiento de sesión Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans.

**Goal:** los equipos de las personas pierden el acceso a los N días del último inicio de sesión hasta que vuelven a iniciarla.
**Architecture:** reloj y estado en `peers`, ajuste en `server_config`; `session_expiry_service` decide; compilador, mesh, firewall y sync lo respetan como otra razón de "sin acceso".
**Tech Stack:** FastAPI, SQLAlchemy, Alembic, React/TS.
**Spec:** docs/superpowers/specs/2026-12-16-vencimiento-sesion-design.md

## Global Constraints
- Apagado por defecto; 1–180 días. Solo equipos de personas (no sitios, routers, máquinas ni exentos).
- `/refresh` nunca extiende la sesión; solo `/login` y `/sso/poll`.
- Vencida = sin rutas, sin firewall abierto, sin mesh, ni remediación.
- La tarea periódica corre solo en el líder.

## Review Focus
1. Prender el ajuste: los equipos sin sesión registrada arrancan ahora; la vista previa avisa cuántos vencen; apagarlo devuelve el acceso.
2. Con aprobación de equipos, otra computadora con la contraseña no renueva la sesión del equipo.
3. App vieja: termina en el login por el 401 de `/refresh`.
4. 409 de sesión única no frena el nuevo inicio de sesión de un equipo vencido.
5. Máquinas (clave de alta) y equipos exentos nunca vencen.

### Task 1: Modelo, migración y servicio
- [ ] Tests: `applies`/`due`/`expired` (persona, máquina, sitio, exento, apagado, NULL); `refresh` marca, audita, revoca refresh tokens y reaplica una vez; `enable` arranca el reloj de los que no tienen.
- [ ] Implementar; migración up/down/up. Commit.

### Task 2: Cumplimiento
- [ ] Tests: `compile_access` vacío (firewall prendido y apagado → DROP en iptables), `compile_client_allowed_ips` `[]` aunque haya remediación o túnel completo, mesh sin enlaces, revisión nueva.
- [ ] Implementar. Commit.

### Task 3: API de cliente
- [ ] Tests: login y SSO arrancan el reloj; refresh no; refresh 401 al vencer; `/config`, `/config/version` y `/status` llevan la marca; nuevo login devuelve el acceso; 409 no frena a un vencido; con aprobación otra clave no renueva.
- [ ] Implementar; tarea periódica en `watch_alerts`. Commit.

### Task 4: API del panel
- [ ] Tests: `GET/PUT /api/system/session-expiry` (validación 1–180, prender arranca relojes), exento y pedir nuevo inicio de sesión (auditados, 400 si el ajuste está apagado o el equipo no aplica), `PeerResponse` con los campos.
- [ ] Implementar. Commit.

### Task 5: Panel
- [ ] Tests (Vitest): tarjeta en Postura, detalle del equipo (vence en / vencida, exento, botón), filtro de la lista. i18n es+en.
- [ ] Implementar; tsc, vitest, build. Commit.

### Task 6: Documentación (CLIENT_API, CHANGELOG).
