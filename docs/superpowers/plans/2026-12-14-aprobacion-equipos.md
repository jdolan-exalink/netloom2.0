# Aprobación de equipos — plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Con "Exigir aprobación de equipos" activo, un equipo nuevo o una clave nueva en el login quedan pendientes hasta que un admin los aprueba.

**Architecture:** Dos columnas en `peers` (`approval_status`, `pending_public_key`), una en `server_config` (`device_approval_required`) y una en `enrollment_keys` (`preapproved`). Un servicio nuevo `approval_service` concentra pedir/aprobar/rechazar; el login, el enroll y el panel lo llaman. Los equipos nuevos pendientes van además con `is_enabled=False`, así WireGuard, compilador, mesh, DNS y relay ya los excluyen.

**Tech Stack:** FastAPI + SQLAlchemy + Alembic (backend), React + TS + Vite + vitest + i18next (frontend).

**Spec:** `docs/superpowers/specs/2026-12-14-aprobacion-equipos-design.md`

## Global Constraints

- Ajuste apagado por defecto; con el ajuste apagado nada cambia (todas las pruebas actuales pasan sin tocarlas).
- Equipos existentes al migrar: `approval_status="approved"` (server_default), `pending_public_key` NULL.
- `enrollment_keys.preapproved` default `True`.
- Valores de `approval_status`: exactamente `"approved"` y `"pending"`.
- Auditoría: `device.approval_requested`, `device.approved`, `device.rejected`.
- Rotación de clave (`POST /client/rotate-key`) nunca pide aprobación.
- Textos de UI en es y en; mensajes de error de la API en español como el resto.
- Migración nueva sobre el head `b31c2d3e4f5a` (o `c41d2e3f4a5b` si #46 ya entró: verificar con `alembic heads`).

## Review Focus

1. Login repetido desde la computadora nueva mientras está pendiente: no crea otro equipo ni pisa la clave pendiente con otra distinta sin quedar pendiente; devuelve `pending` cada vez. → Task 2, `test_repeated_login_while_pending`.
2. Una clave pendiente que ya usa otro equipo: el login responde 400 como hoy, no queda pendiente. → Task 2, `test_pending_key_clash_is_400`.
3. Aprobar cuando la clave pendiente ya la tomó otro equipo mientras tanto: 409 y nada cambia. → Task 3, `test_approve_key_clash_conflict`.
4. Apagar el ajuste con equipos pendientes: siguen pendientes (no se aprueban solos) y se pueden aprobar/rechazar. → Task 3, `test_pending_survive_switch_off`.
5. El botón de encender del panel sobre un equipo nuevo pendiente: 409 "Aprobá el equipo". → Task 3, `test_toggle_refuses_pending`.

---

### Task 1: Modelo, migración y ajuste

**Files:**
- Modify: `backend/app/models/peer.py`, `backend/app/models/server_config.py`, `backend/app/models/enrollment_key.py`
- Create: `backend/alembic/versions/d51e2f3a4b5c_device_approval.py`
- Modify: `backend/app/schemas/system.py` (respuesta y update: `device_approval_required: bool`), `backend/app/schemas/peer.py` (`PeerResponse.approval_status: str`, `pending_public_key: str | None`), esquemas de enrollment keys (`preapproved: bool = True` al crear y en la respuesta)
- Test: `backend/tests/test_device_approval.py`

**Interfaces:**
- Produces: `Peer.approval_status: str` (`server_default="approved"`), `Peer.pending_public_key: str | None`, `ServerConfig.device_approval_required: bool` (`server_default` falso), `EnrollmentKey.preapproved: bool` (`server_default` verdadero).

- [ ] **Step 1:** Tests `test_defaults_after_migration_are_approved` (un `Peer` nuevo sin valores → `approval_status == "approved"`), `test_setting_round_trip` (`PATCH` de settings con `device_approval_required: true` y `GET` lo devuelve), `test_enrollment_key_preapproved_default` (crear clave sin el campo → `preapproved is True` en la respuesta).
- [ ] **Step 2:** `docker exec nl-test python -m pytest -q tests/test_device_approval.py` → FAIL.
- [ ] **Step 3:** Columnas, migración (add_column con server_default; downgrade con `batch_alter_table`), esquemas.
- [ ] **Step 4:** Tests pasan; `alembic upgrade head` / `downgrade -1` / `upgrade head` sobre SQLite vacío sin error.
- [ ] **Step 5:** Commit.

### Task 2: Pedir aprobación desde login y enroll

**Files:**
- Create: `backend/app/services/approval_service.py`
- Modify: `backend/app/routers/client.py` (`_get_or_create_peer`, `client_login`, `client_enroll`, `get_full_config`, `get_config_version`, búsquedas del equipo del usuario), `backend/app/services/enrollment_service.py` (`consume`), `backend/app/schemas/client.py` (`ClientLoginResponse.approval_status: str = "approved"`; mismo campo en la respuesta de `/config` y `/config/version`)
- Test: `backend/tests/test_device_approval.py`

**Interfaces:**
- Produces:
  - `approval_required(db) -> bool`
  - `mark_new_pending(db, peer: Peer) -> None` — `approval_status="pending"`, `is_enabled=False`, auditoría `device.approval_requested`; no hace commit.
  - `request_key(db, peer: Peer, public_key: str) -> bool` — si la clave es igual a la actual devuelve False sin cambios; valida formato y choque (mismo `ValueError` que `adopt_client_key`, también contra `pending_public_key` de otros equipos); si el equipo es pendiente nuevo adopta directo y devuelve False; si no, guarda `pending_public_key`, audita y devuelve True.
  - `status_for_client(peer: Peer) -> str` — `"pending"` si `approval_status == "pending"` o `pending_public_key` no es NULL, si no `"approved"`.
- Comportamiento:
  - Buscar el equipo del usuario en login/config/version **incluyendo** los pendientes nuevos (`is_enabled=False` con `approval_status="pending"`), para no crear un segundo equipo.
  - Login con ajuste activo: equipo creado ahora → `mark_new_pending`; clave distinta → `request_key` en vez de `_adopt_or_400`. Con ajuste apagado, flujo actual.
  - Enroll: si `key.preapproved` es False y el ajuste está activo → `mark_new_pending`.
  - `/config` de un equipo pendiente nuevo: 200 con `approval_status: "pending"` y sin bloque de túnel utilizable (`peer` presente pero `allowed_ips: []`). Con clave pendiente: la config de siempre más `approval_status: "pending"`.

- [ ] **Step 1:** Tests: `test_first_login_creates_pending_device` (ajuste activo → respuesta `approval_status == "pending"`, peer `is_enabled is False`, no aparece en `wg_service` config generada), `test_login_with_new_key_keeps_old_key` (equipo aprobado con clave A, login con clave B → `public_key == A`, `pending_public_key == B`, `approval_status` de respuesta `"pending"`), `test_repeated_login_while_pending` (dos logins con B → un solo peer del usuario, `pending_public_key == B`), `test_pending_key_clash_is_400`, `test_same_key_login_is_approved`, `test_rotate_key_never_pending` (ajuste activo, `rotate-key` → clave cambia directo), `test_enroll_not_preapproved_is_pending`, `test_enroll_preapproved_default`, `test_switch_off_keeps_old_behaviour` (ajuste apagado → clave B adoptada directo).
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Implementar `approval_service` y los cambios en client/enrollment.
- [ ] **Step 4:** `pytest -q tests/test_device_approval.py tests/test_client*.py tests/test_enrollment*.py` → PASS.
- [ ] **Step 5:** Commit.

### Task 3: Aprobar y rechazar desde el panel, alerta

**Files:**
- Modify: `backend/app/services/approval_service.py`, `backend/app/routers/peers.py`, `backend/app/services/peer_service.py` (`toggle_peer`), `backend/app/services/alert_service.py`
- Test: `backend/tests/test_device_approval.py`

**Interfaces:**
- Produces:
  - `approve(db, peer: Peer, by_user_id: int) -> Peer` — pendiente nuevo: `approval_status="approved"`, `is_enabled=True`; clave pendiente: pasa a `public_key` con la lógica de `adopt_client_key` (`private_key=""`, `key_source="client"`, `key_rotated_at`), `pending_public_key=None`. Sube `config_revision` (vía `sync_service.refresh_revisions` o el incremento que usa el resto), commit, `wg_service.apply_config`, auditoría `device.approved`. Lanza `ApprovalConflict(ValueError)` si la clave ya la usa otro equipo, y `ValueError` si no hay nada pendiente.
  - `reject(db, peer: Peer, by_user_id: int) -> Peer` — clave pendiente: `pending_public_key=None`; pendiente nuevo: `revoked_at=ahora`, sigue deshabilitado. Auditoría `device.rejected`.
  - Endpoints `POST /api/v1/peers/{peer_id}/approve` y `POST /api/v1/peers/{peer_id}/reject` → `PeerResponse`; mismos permisos y alcance por organización que `/toggle` (`require_admin`, `current_org`); 409 para `ApprovalConflict`, 400 si no hay nada pendiente.
  - `toggle_peer`: si `approval_status == "pending"` → `ValueError("Aprobá el equipo antes de encenderlo")`, el router devuelve 409.
  - Alertas: `PeerState.approval_pending: bool`; `evaluate` agrega `DesiredAlert(key=f"device_pending:{id}", kind="device_pending", severity="warning", subject=name, subject_id=id, message=f"«{name}» espera aprobación")` aunque el equipo esté deshabilitado.

- [ ] **Step 1:** Tests: `test_approve_new_device_enables_it`, `test_approve_key_swaps_key_and_bumps_revision`, `test_approve_key_clash_conflict` (409, nada cambia), `test_reject_key_keeps_old_key`, `test_reject_new_device_revokes_it`, `test_approve_nothing_pending_400`, `test_toggle_refuses_pending`, `test_pending_survive_switch_off`, `test_pending_alert_opens_and_closes` (aparece al pedir, se cierra al aprobar), `test_approval_is_org_scoped` (admin de otra org → 404), `test_readonly_cannot_approve` (403).
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Implementar.
- [ ] **Step 4:** Suite backend completa: `docker exec nl-test python -m pytest -q -p no:cacheprovider` → todo PASS.
- [ ] **Step 5:** Commit.

### Task 4: Panel (frontend)

**Files:**
- Modify: `frontend/src/api/peers.ts` (`approvePeer(id)`, `rejectPeer(id)`, tipo `Peer` con `approval_status`, `pending_public_key`), `frontend/src/api/system.ts` (`device_approval_required`), `frontend/src/api/enrollment.ts` (`preapproved`)
- Modify: `frontend/src/pages/devices/DeviceFilters.tsx` (filtro `"pending"`: `approval_status === "pending" || pending_public_key != null`), `DeviceTable.tsx` (insignia "Pendiente" y botones Aprobar/Rechazar en la fila), `DeviceDetail.tsx` (aviso con la clave pendiente abreviada y los dos botones), `EnrollDialog.tsx` (casilla "Preaprobado", marcada)
- Create: `frontend/src/pages/settings/ApprovalSwitch.tsx` (mismo patrón que `MeshSwitch.tsx`), usado en `ServerPage.tsx`
- Modify: i18n `frontend/src/i18n/sections/{es,en}/` (claves `devices.filters.pending`, `devices.approval.*`, `settings.approval.*`)
- Test: `frontend/src/pages/devices/approval.test.tsx`, `frontend/src/pages/settings/approval-switch.test.tsx`

**Interfaces:**
- Consumes: endpoints de Task 3, campos de Task 1.
- Rechazar pide confirmación con el `ConfirmDialog` existente; Aprobar no. Ambos muestran toast y recargan la lista.

- [ ] **Step 1:** Tests: el filtro "Pendientes" cuenta y muestra solo pendientes; clic en Aprobar llama `approvePeer(id)`; Rechazar abre confirmación y luego llama `rejectPeer(id)`; el switch de ajustes envía `device_approval_required`.
- [ ] **Step 2:** `cd frontend && npx vitest run src/pages/devices/approval.test.tsx src/pages/settings/approval-switch.test.tsx` → FAIL.
- [ ] **Step 3:** Implementar.
- [ ] **Step 4:** `npx vitest run` y `npx tsc --noEmit` y `npm run build` → OK.
- [ ] **Step 5:** Commit.

### Task 5: Documentación

**Files:**
- Modify: `docs/CLIENT_API.md` (`approval_status` en login, `/config`, `/config/version`; qué hacer: mostrar "Esperando aprobación del administrador" y seguir sondeando o escuchar `config_changed`), `CHANGELOG.md` (Unreleased → Added), `docs/ROADMAP.md` (sacar "Aprobación de equipos" de NetLoom 3 y sumarlo a "Sin publicar")

- [ ] **Step 1:** Escribir y commit.
