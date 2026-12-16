# Invitaciones por email Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Invitar personas por email con rol y grupos; aceptar con contraseña o SSO.

**Architecture:** Modelo `Invitation` + `invitation_service` (sin HTTP) + `mail_service` (smtplib); router admin `/api/v1/invitations`, públicos `/api/auth/invitations/{token}`, SMTP en `/api/system/smtp`; página pública `/invite/:token` en la SPA.

**Tech Stack:** FastAPI, SQLAlchemy, Alembic; React + react-query + react-i18next.

**Spec:** docs/superpowers/specs/2026-12-16-invitaciones-design.md

## Global Constraints
- Token `nli_` guardado como sha256; se muestra solo al crear o reenviar.
- SMTP nunca bloquea ni se envía en tests (smtplib mockeado).
- Migración revisa `c0d1e2f3a4b5`; SQLite y PostgreSQL.
- Textos es + en con las mismas claves.

## Review Focus
- Un admin de una organización no ve ni toca invitaciones de otra (404).
- El email del SSO tiene que coincidir con el invitado; una identidad ya vinculada no crea otra cuenta.
- Token vencido/revocado/usado: nunca crea cuenta.
- La respuesta pública no expone nada más que organización, email y rol.

### Task 1: Modelo, migración, servicio y API de administración (tests/test_invitations.py: crear, duplicado pendiente, email existente, grupos de otra organización, listar con estados, reenviar, revocar, aislamiento por organización, auditoría, migración). Commit.
### Task 2: Email (mail_service, columnas smtp_*, `/api/system/smtp` con prueba; envío al crear/reenviar, errores guardados). Commit.
### Task 3: Aceptar: resumen público, contraseña (panel → sesión, VPN → sin sesión), SSO (start con invite, callback), limitador y CSRF. Commit.
### Task 4: Panel: diálogo de invitación, sección de invitaciones, SMTP en Ajustes → Servidor, página `/invite/:token`. Tests vitest, tsc, build. Commit.
### Task 5: Documentación (docs/INVITACIONES.md, CHANGELOG). Suite completa.
