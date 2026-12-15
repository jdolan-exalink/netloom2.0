# SSO en los clientes — plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** La app de escritorio entra a la VPN con el SSO (OIDC) del panel: el hub hace de intermediario, la app recoge la sesión con un secreto.

**Architecture:** Tabla `client_sso_logins` + endpoints `POST /api/v1/client/sso/start` y `/sso/poll` (API de clientes), `GET /api/auth/oidc/client/{id}` (panel, abre el proveedor) y la vuelta existente `GET /api/auth/oidc/callback`, que reconoce `state = "c.<id>"`. El final del login por contraseña se extrae a una función común.

**Tech Stack:** FastAPI, SQLAlchemy, Alembic, python-jose (OIDC ya existente en `app/services/oidc_service.py`), React/TS para el ajuste.

**Spec:** `docs/superpowers/specs/2026-12-14-sso-clientes-design.md`

## Global Constraints

- Vence a los **10 minutos**; cada login se recoge **una sola vez**.
- El secreto de consulta nunca va en el enlace del navegador; se guarda solo su hash (SHA-256).
- `oidc_client_autoprovision` prendido por defecto. Usuarios creados: `is_admin=False`, `auth_source="oidc"`, sin contraseña local, grupo por defecto de la organización.
- Auditoría: `client.sso_login`, `client.sso_provisioned`, `client.sso_refused`.
- Mensaje de rechazo: "Tu cuenta no tiene acceso a la VPN".
- Migración sobre el head `d51e2f3a4b5c`.

## Review Focus

1. Poll con secreto equivocado o con un login ajeno: nunca devuelve tokens. → Task 3, `test_poll_needs_the_secret`.
2. Recoger dos veces el mismo login: la segunda es 410. → Task 3, `test_login_is_collected_once`.
3. Login vencido (más de 10 min): el enlace del navegador y el poll fallan. → Task 3, `test_expired_login`.
4. Volver al callback con `c.<id>` de un login que ya terminó (replay): no reabre nada. → Task 3, `test_callback_replay_refused`.
5. Aprobación de equipos activa sin `public_key` en el start: 400 ahí mismo, antes de abrir el navegador. → Task 3, `test_start_requires_key_with_approval`.

---

### Task 1: Modelo, migración y ajustes

**Files:** `backend/app/models/client_sso_login.py` (nuevo, registrado donde se importan los modelos), `backend/app/models/server_config.py` (`oidc_redirect_uri: str | None`, `oidc_client_autoprovision: bool` default True), `backend/alembic/versions/e61f2a3b4c5d_client_sso.py`, `backend/app/routers/sso.py` (guardar `oidc_redirect_uri` en PUT; exponer y aceptar `oidc_client_autoprovision`), `backend/app/routers/client.py` (`GET /settings` → `"sso": {"enabled": bool, "label": str | None}`), test `backend/tests/test_client_sso.py`.

**Interfaces:** Produces `ClientSsoLogin(id: str PK, secret_hash, state, nonce, verifier, public_key, os, status, message, user_id, created_at, expires_at)`; `sso_available(cfg) -> bool` (configured + `oidc_redirect_uri`).

- [ ] Tests `test_put_sso_saves_the_redirect_uri`, `test_client_settings_advertise_sso` (sin `oidc_redirect_uri` → `enabled False`), `test_autoprovision_setting_round_trip`. FAIL → implementar → PASS → migración up/down/up → commit.

### Task 2: Final del login compartido

**Files:** `backend/app/routers/client.py`.

**Interfaces:** Produces `_complete_client_login(db, user, request, response, public_key: str | None, method: str) -> ClientLoginResponse` (chequeo 409 de sesión activa, aprobación, alta del equipo, tokens atados a la clave, cookie, auditoría `client.login` con `details={"method": method}`).

- [ ] Sin pruebas nuevas (refactor): la suite actual de login/aprobación (`tests/test_device_approval.py tests/test_client_keys.py tests/test_client*.py`) PASA antes y después → commit.

### Task 3: Flujo SSO de cliente

**Files:** `backend/app/services/client_sso_service.py` (nuevo), `backend/app/routers/client.py` (`/sso/start`, `/sso/poll`), `backend/app/routers/auth.py` (`/oidc/client/{id}` y rama `c.` en el callback), `backend/app/services/identity.py` (`provision_vpn_user(db, email, subject, org_id) -> User`), test `backend/tests/test_client_sso.py`.

**Interfaces:**
- `start(db, public_key, os) -> (login, secret)`; `POST /sso/start` → `{"login_id", "secret", "browser_url", "poll_interval": 2, "expires_in": 600}`; 404 si SSO no disponible; con aprobación activa sin `public_key` → 400; clave inválida o de otro equipo → 400.
- `GET /api/auth/oidc/client/{id}` (panel): login pendiente y vigente → 303 al proveedor con `redirect_uri = cfg.oidc_redirect_uri` y `state = "c.<id>"`; si no, página HTML de error.
- Callback con `state` `c.<id>`: canjea el código con el verifier del login; identifica (subject / email verificado / alta automática); marca `authenticated` + `user_id` o `failed` + mensaje; responde HTML "Listo, volvé a la app NetLoom" o el error. Un login que no está `pending` → error, sin cambios.
- `POST /sso/poll {"login_id", "secret"}` → 202 `{"status": "pending"}`; 200 con `ClientLoginResponse` (vía `_complete_client_login`, método `"oidc"`) y pasa a `consumed`; 401 `failed` con mensaje; 410 vencido o ya recogido; 404 id/secret desconocido.

- [ ] Tests: `test_sso_login_end_to_end` (usuario existente por email → tokens, `oidc_subject` vinculado, `/config` funciona), `test_sso_provisions_vpn_user_for_owned_domain` (`is_admin False`, grupo por defecto, sin acceso al panel), `test_sso_refuses_unknown_domain`, `test_autoprovision_off_refuses`, `test_inactive_user_refused`, `test_poll_needs_the_secret`, `test_login_is_collected_once`, `test_expired_login`, `test_callback_replay_refused`, `test_start_requires_key_with_approval`, `test_sso_with_approval_leaves_device_pending`, `test_dashboard_sso_unchanged` (el flujo del panel sigue pasando: `tests/test_roles_mfa_oidc.py`). FAIL → implementar → PASS → suite completa → commit.

### Task 4: Ajuste en el panel

**Files:** `frontend/src/pages/settings/SsoPage.tsx`, su API/tipos, i18n es/en, test nuevo en `frontend/src/pages/settings/`.

- [ ] Test: la página muestra el interruptor "Crear usuarios de VPN nuevos desde SSO" y envía `oidc_client_autoprovision`; y el texto que explica que la app usa la misma dirección de vuelta. FAIL → implementar (reusar `SwitchRow`) → vitest, tsc, build → commit.

### Task 5: Documentación

- [ ] `docs/CLIENT_API.md` (sección "Single sign-on" con el flujo, estados del poll y el límite de alcance del panel), `CHANGELOG.md`, `docs/ROADMAP.md` (sacar "SSO en los clientes" de NetLoom 3) → commit.
