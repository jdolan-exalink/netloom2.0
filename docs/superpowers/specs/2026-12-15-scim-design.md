# Aprovisionamiento SCIM — diseño (4b de la sincronización de directorio)

## Por qué
Entra ID, Okta, JumpCloud, OneLogin y Authentik no hablan LDAP con NetLoom: empujan personas y
grupos por SCIM 2.0 (RFC 7643/7644). Con eso, una baja en el proveedor de identidad apaga a la
persona y a sus equipos en NetLoom en minutos, y los grupos del proveedor deciden a qué accede,
sin cargar nada a mano. Las personas entran con el SSO (OIDC), que ya las encuentra por email.

## Qué ve el administrador
Ajustes → SSO → **Aprovisionamiento SCIM** (solo superadministrador):
- La URL base (`https://<panel>/api/scim/v2`) para pegar en el proveedor.
- Tokens SCIM: nombre, organización, prefijo, creado, último uso; **Crear** (se muestra una sola
  vez) y **Revocar**. Cada token pertenece a una organización: lo que empuja queda en ella.
- Grupos recibidos por SCIM, con un selector "Grupo de NetLoom" para vincular cada uno. Al
  llegar, un grupo se vincula solo si en la organización hay un grupo de NetLoom con el mismo
  nombre (sin distinguir mayúsculas).

## Reglas
- Autenticación: `Authorization: Bearer nls_…`, guardado como hash (como los tokens de API). Sin
  token válido: 401. Sin CSRF (no hay cookies).
- `POST /Users`: crea la persona (`auth_source=scim`, sin contraseña local, en la organización del
  token), `email` = el primario o `userName` si parece un email. Si ya existe una persona con ese
  usuario: si es de SCIM, de la misma organización y fue borrada por SCIM, se vuelve a vincular;
  si no, 409 `uniqueness` (nunca se adueña de cuentas locales, de AD ni de otra organización).
- `active=false` (PATCH o PUT): desactiva, revoca sesiones y apaga sus equipos; `active=true` la
  reactiva solo si la desactivó SCIM (`disabled_by_sync`).
- `DELETE /Users/{id}`: desactiva igual y la desvincula de SCIM (después da 404); la cuenta queda
  desactivada en NetLoom, con su historial.
- Grupos: `POST/PUT/PATCH/DELETE /Groups` guardan el grupo y sus miembros. Los grupos de NetLoom
  de una persona de SCIM = los vinculados a sus grupos SCIM (se reemplazan, como en el login de
  AD), y se aplican los permisos.
- Nunca se tocan cuentas locales, de AD ni superadministradores, aunque se las nombre.
- Lo que el proveedor usa: `GET /Users?filter=userName eq "x"` y `externalId eq`, `GET /Groups?
  filter=displayName eq "x"`, paginado `startIndex`/`count`, PATCH con `op` en cualquier
  mayúscula y valores `"True"/"False"` en texto (Entra), `/ServiceProviderConfig`,
  `/ResourceTypes`, `/Schemas`. Errores con el formato SCIM (`schemas`, `status`, `detail`).
- Auditoría: `scim.user.create`, `scim.user.disable`, `scim.user.enable`, `scim.user.delete`,
  `scim.group.*` y la creación/revocación de tokens.

## Cómo
- Tablas: `scim_tokens` (org_id, name, prefix, token_hash único, created_at, last_used_at,
  revoked_at), `scim_groups` (id uuid, org_id, display_name, external_id, peer_group_id
  nullable → peer_groups SET NULL), `scim_group_members` (scim_group_id, user_id).
  `users.scim_id` (uuid único, nullable) y `users.scim_external_id`.
- `app/services/scim_service.py` (lógica, sin HTTP) y `app/routers/scim.py` (`/api/scim/v2`,
  respuestas `application/scim+json`). Panel: `/api/system/scim/tokens` y `/api/system/scim/groups`.
- Migración encadenada a la de la sincronización con AD (`e61f0a1b2c3d`).

## Fuera de alcance
Google Workspace (no tiene SCIM saliente: necesita cuenta de servicio), `Bulk`, `sort`, `ETag`,
atributos extra (nombre para mostrar, teléfono), filtros más allá de `eq`.
