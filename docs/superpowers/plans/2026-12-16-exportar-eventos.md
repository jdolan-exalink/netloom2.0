# Exportar eventos (SIEM) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Mandar la auditoría (y, si se pide, los eventos de conexión) a webhooks HTTPS y servidores syslog, con cola, reintentos y filtros.

**Architecture:** Tablas `event_export_destinations` + `event_export_outbox`; `audit_service.log` y `log_connection` encolan en su transacción; `event_export_service` (formato, filtros, worker) + `event_export_transport` (httpx, sockets); router `/api/system/event-export`; worker `watch_event_export` solo en el líder; página `/system/siem`.

**Tech Stack:** FastAPI, SQLAlchemy, Alembic, httpx; React + react-query + react-i18next.

**Spec:** docs/superpowers/specs/2026-12-16-exportar-eventos-design.md

## Global Constraints
- Migración `51e400000001`, `down_revision = "9057e0c40001"`; SQLite y PostgreSQL.
- Ningún test manda tráfico real (httpx.MockTransport, sockets y DNS falsos).
- Encolar nunca hace fallar el pedido que generó el evento.
- Secretos cifrados con `secret_box`, nunca en respuestas ni en la auditoría.
- Textos es + en con las mismas claves.

## Review Focus
- Un error al armar el evento no pierde la auditoría ni rompe el pedido.
- No se siguen redirecciones; solo https; direcciones loopback/link-local rechazadas.
- El tope descarta las pendientes más viejas y las cuenta.
- La firma HMAC se puede verificar con lo que dice docs/SIEM.md.

### Task 1: Modelo, migración, formato y encolado (tests/test_event_export.py: formato v1, filtros por organización y prefijo, conexión opt-in, destino pausado, error al encolar no rompe, secretos tapados, migración). Commit.
### Task 2: Transporte y worker (webhook con encabezado, firma, NDJSON, 3xx/timeout como error, syslog RFC 5424 UDP/TCP/TLS con JSON y CEF, chequeo de direcciones; lotes, reintentos con espera, `failed`, tope, poda a 7 días, worker en main solo en el líder). Commit.
### Task 3: API (CRUD, validaciones, secretos nunca devueltos, cambio de host exige secreto, prueba, estado, auditoría sin secretos, solo superadmin). Commit.
### Task 4: Panel: tarjeta en Integraciones, página `/system/siem` con lista, alta/edición, prueba y borrado con confirmación. Tests vitest, tsc, build. Commit.
### Task 5: Documentación (docs/SIEM.md, CHANGELOG con la migración). Suite completa.
