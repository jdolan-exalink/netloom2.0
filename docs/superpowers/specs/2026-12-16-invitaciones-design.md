# Invitaciones por email — diseño

## Por qué
Hoy un administrador crea la cuenta, inventa una contraseña y se la pasa a la persona por otro
canal. NetBird y Netmaker invitan por email: la persona recibe un enlace, elige su contraseña (o
entra con el SSO de la empresa) y queda con el rol y los grupos que eligió el administrador.

## Qué ve el administrador
Gestión → Personas:
- Botón **Invitar por email** junto a **Crear persona**. Diálogo: email, rol, grupos, vence en
  (1–30 días, 7 por defecto) e idioma del email (es/en). Superadministrador con varias
  organizaciones: además la organización.
- Al crear: si hay SMTP configurado se manda el email; el diálogo muestra el enlace para copiar
  siempre (el token se guarda como hash: después no se puede volver a ver) y, si el envío falló o
  no hay SMTP, lo dice. La invitación queda creada igual.
- Sección **Invitaciones** debajo de la lista de personas: email, rol, estado (pendiente,
  aceptada, vencida, revocada), vence, quién invitó. Acciones: **Reenviar** (token y vencimiento
  nuevos; muestra el enlace nuevo) y **Revocar** (con confirmación).

Ajustes → Servidor → **Email (SMTP)** (solo superadministrador, como SSO): servidor, puerto, TLS
(STARTTLS, TLS directo o ninguno), usuario, contraseña (cifrada como el secreto de OIDC), remitente
y **Enviar email de prueba**.

## Roles
Los mismos que las cuentas: `admin`, `operator`, `viewer` (entran al panel) y `user`: solo VPN
(`is_admin=false`, entra desde la app). Nunca superadministrador. Una persona de VPN queda con
`role=viewer` guardado, así si después la hacen administradora arranca con lo mínimo.

## Aceptar
Página pública `/invite/:token` (fuera del panel, como /login):
- Muestra organización, email y rol (nada más) y, si el SSO está configurado, el botón
  "Entrar con …".
- **Contraseña**: usuario (sugerido a partir del email, editable, mismas reglas que al crear) y
  contraseña dos veces (8–128). Crea la cuenta `local` sin cambio de contraseña pendiente. Si el
  rol entra al panel inicia sesión y va a `/` (si el servidor exige MFA, el panel pide
  configurarla, como a cualquier administrador); si es solo VPN muestra "descargá la app y entrá
  con tu usuario".
- **SSO**: `/api/auth/oidc/start?invite=<token>` guarda el token en la cookie firmada del inicio.
  En la vuelta, el email del proveedor tiene que ser el de la invitación (sin distinguir
  mayúsculas y sin `email_verified=false`) y la identidad no puede estar ya vinculada. Crea la
  cuenta `oidc` vinculada (`oidc_subject`), sin contraseña local. Panel → sesión y `/`; VPN →
  `/invite/done`.
- La cuenta queda en la organización de la invitación, con el grupo "All" (como al crear una
  persona) más los grupos elegidos que sigan existiendo; se aplican los permisos.
- Token vencido, revocado o ya usado: 410 con `invitation_expired|revoked|accepted`; token
  desconocido: 404 `invitation_not_found`. La página lo explica.
- Si mientras tanto alguien tomó ese email o ese usuario: 409, la invitación sigue pendiente.

## Reglas
- Una invitación **pendiente** por email y organización (409; se reenvía la existente). No se
  invita un email que ya tiene cuenta (409).
- Token `nli_` + 32 bytes aleatorios; se guarda solo el sha256. Reenviar lo reemplaza.
- Endpoints públicos con el limitador de intentos de /login (10 por minuto por IP, cualquier
  método) y sin CSRF (todavía no hay sesión; el token del enlace es el secreto), igual que /login.
- El SMTP nunca bloquea: timeout de 10 s; el error se guarda en la invitación
  (`email_error`) y se muestra. Sin SMTP: `email_status=not_configured`.
- Auditoría: `invitation.create`, `invitation.resend`, `invitation.revoke`,
  `invitation.accept` (método `password` u `oidc`), `smtp.settings`, `smtp.test`. Nunca el token.
- Las personas de SCIM y AD no cambian.

## Cómo
- Tabla `invitations`: org_id, email (minúsculas), role, group_ids (JSON), language, token_hash
  único, created_by (users SET NULL), created_at, expires_at, accepted_at, accepted_user_id
  (users SET NULL), revoked_at, email_sent_at, email_error. Columnas `smtp_*` en server_config.
- `app/services/invitation_service.py` (lógica), `app/services/mail_service.py` (smtplib),
  `app/routers/invitations.py` (admin `/api/v1/invitations` y públicos
  `/api/auth/invitations/{token}`), `app/routers/smtp.py` (`/api/system/smtp`).
- Migración encadenada a `c0d1e2f3a4b5` (MDM/EDR).
- Enlace: `<base del pedido del admin>/invite/<token>`.

## Fuera de alcance
Invitar en lote (CSV), plantillas de email editables, recordatorios automáticos antes de vencer,
invitar a superadministradores.
