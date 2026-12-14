# SSO en los clientes — diseño

Fecha: 2026-12-14 · Estado: aprobado ("hacelo como lo pensás")

## Para qué

Que la gente entre a la VPN desde la app con el mismo SSO (OpenID Connect: Google, Entra,
Okta…) que ya usa el panel, sin contraseña local ni de AD. La empresa no mantiene contraseñas
aparte para la VPN.

## Cómo lo ve la persona

1. En la app, "Entrar con SSO" junto a usuario y contraseña.
2. La app muestra un código corto y abre el navegador; la persona entra con su proveedor,
   escribe el código en la página del panel y ve "Listo, volvé a la app NetLoom". (Agregado en
   la revisión final: sin el código, quien inicia un login podría mandarle el enlace a otro y
   quedarse con su sesión.)
3. La app queda conectada sola (sesión de cliente normal: access + refresh).

## Reglas

- Identificación igual que el panel: por la cuenta SSO ya vinculada (`users.oidc_subject`) o
  por email verificado (se vincula en ese momento).
- Persona desconocida cuyo dominio pertenece a una organización (`identity.org_for_email`):
  se crea como **usuario de VPN** de esa organización (sin acceso al panel: `is_admin=False`,
  sin contraseña local, `auth_source="oidc"`) con los accesos por defecto de la organización
  (grupo "All", como las claves de alta). Ajuste del SSO `oidc_client_autoprovision`
  (prendido por defecto) para apagarlo.
- Sin cuenta y sin organización dueña del dominio (o con la creación apagada): "Tu cuenta no
  tiene acceso a la VPN". Cuenta inactiva: igual.
- Después de identificar a la persona vale todo lo del login por contraseña: una sesión por
  usuario (409), aprobación de equipos (con la aprobación activa hace falta `public_key` y el
  equipo nuevo o la clave nueva esperan), sesión atada a la clave, `approval_status`.
- Auditoría: `client.sso_login`, `client.sso_provisioned`, `client.sso_refused`.

## No objetivos

- Cambios en la app de escritorio (se documenta el contrato en `docs/CLIENT_API.md`).
- Mapear grupos del proveedor a grupos de NetLoom (como AD): queda para "sincronización de
  directorio".
- Device flow (RFC 8628) o redirección a loopback en la app.

## Anti-objetivos

- Que el enlace que abre el navegador alcance para obtener la sesión: solo la app que inició
  el login (con su secreto) puede recogerla.
- Que el SSO dé acceso al panel a quien no lo tenía.

## Enfoques

1. **El hub hace de intermediario (elegido).** La app pide un login (`POST /sso/start`),
   recibe un enlace del panel y un secreto; el navegador va al panel, que redirige al
   proveedor con la **misma dirección de vuelta ya registrada** para el panel; la vuelta
   reconoce que es un login de cliente y lo marca listo; la app consulta (`POST /sso/poll`)
   con su secreto y recibe la sesión. El admin no registra nada nuevo.
2. Redirección a loopback (`http://127.0.0.1:puerto`) con PKCE en la app: estándar para apps
   nativas, pero hay que registrar otra dirección (y en Google otro tipo de cliente) en cada
   proveedor, y la app maneja el código.
3. Device flow: no todos los proveedores lo soportan y la persona tipea un código.

**Límite conocido del enfoque 1:** el navegador tiene que llegar a la dirección del panel que
está registrada en el proveedor. Si el panel solo se ve desde la oficina, el SSO de la app solo
funciona ahí.

## Decisiones de construcción

- La dirección de vuelta del panel se guarda al guardar los ajustes de SSO
  (`server_config.oidc_redirect_uri`), porque la API de clientes (7772) no conoce la URL del
  panel. Hasta que el admin guarde los ajustes de SSO una vez, la app no ofrece SSO.
- Tabla `client_sso_logins`: id público (va en el enlace), hash del secreto de consulta,
  state/nonce/verifier de OIDC, `public_key` y OS pedidos al iniciar, estado
  (`pending` → `authenticated` → `consumed`, o `failed` con mensaje), `user_id`, vence a los
  10 minutos. Cada login se recoge una sola vez.
- `state` de OIDC en el login de cliente = `c.<id público>`; la vuelta del panel lo distingue
  del login del panel (que usa cookie).
- `GET /settings` de clientes informa `sso: {enabled, label}`.
- El final del login por contraseña (409, aprobación, alta del equipo, tokens) se extrae a una
  función común que usan los dos caminos.
