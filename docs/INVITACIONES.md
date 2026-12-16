# Invitaciones por email

Un administrador invita a una persona por email; ella abre el enlace, elige su contraseña (o entra
con el SSO de la empresa) y queda con el rol y los grupos que le asignaron. No hace falta
inventarle una contraseña ni pasársela por otro canal.

## Invitar
Gestión → Personas → **Invitar por email** (rol admin de la organización):

- **Email**, **rol** (Administrador, Operador, Solo lectura: entran al panel; Usuario de VPN: solo
  se conecta desde la app), **grupos** (además del grupo All, como cualquier persona nueva),
  **vence en** 1 a 30 días (7 por defecto) e **idioma del email** (español o inglés).
- Al crear se muestra el **enlace** para copiar. Se ve solo ahora: NetLoom guarda un hash del
  token. Si se pierde, **Reenviar** genera un enlace y un vencimiento nuevos (el anterior deja de
  servir).
- La sección **Invitaciones** lista las pendientes (y, a pedido, las aceptadas, vencidas y
  revocadas) con **Reenviar** y **Revocar**.
- Una sola invitación pendiente por email y organización, y nunca para un email que ya tiene cuenta.
- Superadministradores con varias organizaciones, mirando **todas**, eligen en cuál queda la
  persona (y solo se ofrecen los grupos de esa organización). Con una organización activa, la
  invitación va a esa. Un administrador de organización no puede elegir otra (`org_id` → 403).

## Email (SMTP), opcional
Ajustes → Servidor → **Email (SMTP)** (superadministrador): servidor, seguridad (STARTTLS, TLS
directo o ninguna), puerto, usuario y contraseña (guardada cifrada con `NETLOOM_SECRET_KEY`, como
el secreto de OIDC) y remitente (`NetLoom <vpn@empresa.com>`). **Enviar email de prueba** confirma
que sale.

Si cambiás el servidor, el usuario o la seguridad, hay que volver a cargar la contraseña (o
borrarla): la guardada nunca se manda a otro servidor.

**URL pública del panel** (opcional, en la misma pantalla): la dirección con la que se arman los
enlaces de las invitaciones, por ejemplo `https://vpn.empresa.com`. Tiene que ser `http(s)://host`
con puerto opcional, sin ruta ni parámetros. Vacía: se usa la dirección con la que el
administrador abrió el panel.

Con SMTP configurado, crear o reenviar una invitación manda el email (texto y HTML, en el idioma
elegido). Si el servidor tiene apps para descargar (docs/DESCARGAS.md), el email agrega "Bajá la app
desde <link>" con la página `/descargas`. Si el envío falla, la invitación queda creada igual: el panel muestra el error y el
enlace para copiar (los administradores de organización ven un aviso genérico; el detalle del
servidor de correo lo ven los superadministradores y queda en el log del servidor). Sin SMTP, el panel muestra el enlace para mandarlo por otro medio.

## Aceptar
La persona abre `https://<panel>/invite/<token>`. La página muestra la organización, su email y el
rol, nada más.

- **Con contraseña**: elige su usuario (se sugiere uno a partir del email) y una contraseña de 8 a
  128 caracteres. Si el rol entra al panel, queda con la sesión iniciada; si el servidor exige
  verificación en dos pasos, el panel se la pide antes de seguir, como a cualquier administrador.
  Un usuario de VPN ve cómo seguir: instalar la app e iniciar sesión con su usuario.
- **Con SSO** (si OpenID Connect está configurado): **Entrar con …**. El email que devuelve el
  proveedor tiene que ser el invitado y venir **verificado**: el claim `email_verified` tiene que
  ser `true` (o el texto `"true"`). Si falta o es falso, se rechaza con `sso_email_unverified` y
  la persona puede elegir una contraseña. La cuenta queda
  vinculada a esa identidad, sin contraseña local.

Un enlace vencido, revocado o ya usado lo dice y no crea nada. Si en el medio alguien tomó ese
usuario, se elige otro; la invitación sigue pendiente.

## Seguridad
- Token `nli_` de 32 bytes aleatorios; en la base solo su SHA-256. El token nunca va a la
  auditoría y se tapa en los logs (`nli_[redacted]`, también `?invite=`).
- Los endpoints públicos (`GET /api/auth/invitations/{token}` y `POST …/accept`) tienen su propio
  límite por IP, aparte del inicio de sesión (una oficina entera abriendo el enlace no bloquea el
  login del panel): cuentan cada `accept` y cada lectura fallida (404/410); 10 por minuto,
  después 10 minutos bloqueado. No usan CSRF (todavía no hay sesión; el token del enlace es el secreto), igual que `/api/auth/login`.
- Las respuestas públicas solo dicen organización, email y rol.
- Auditoría: `invitation.create`, `invitation.resend`, `invitation.revoke`, `invitation.accept`
  (con el método: `password` u `oidc`), `invitation.sso_refused`, `smtp.settings` y `smtp.test`.
- Las personas de SCIM y Active Directory no cambian.

## API
| Método | Ruta | Quién |
| --- | --- | --- |
| GET | `/api/v1/invitations?status=pending\|accepted\|expired\|revoked` | administradores (lectura) |
| POST | `/api/v1/invitations` `{email, role, group_ids, expires_in_days, language, org_id?}` | rol admin |
| POST | `/api/v1/invitations/{id}/resend` `{expires_in_days?, language?}` | rol admin |
| POST | `/api/v1/invitations/{id}/revoke` | rol admin |
| GET | `/api/auth/invitations/{token}` | público |
| POST | `/api/auth/invitations/{token}/accept` `{username, password, password_confirm}` | público |
| GET | `/api/auth/oidc/start?invite={token}` | público (redirección al proveedor) |
| GET/PUT | `/api/system/smtp` (`{host, port, tls, username, password?, from_address, public_url}`), POST `/api/system/smtp/test` `{to}` | superadministrador |

Crear y reenviar devuelven `token`, `invite_url` y `email_status` (`sent`, `failed` o
`not_configured`). Errores del lado público: 404 `invitation_not_found`; 410
`invitation_expired`, `invitation_revoked` o `invitation_accepted`; 409 `email_taken` o
`username_taken`; 400 `password_mismatch`. Por SSO (en `/invite/{token}?sso_error=`):
`sso_email_mismatch`, `sso_email_unverified`, `sso_identity_linked`.
