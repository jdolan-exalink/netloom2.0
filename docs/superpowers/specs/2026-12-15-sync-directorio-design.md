# Sincronización de directorio — diseño

## Por qué
Hoy una persona de AD aparece en NetLoom recién cuando inicia sesión, y sus grupos se actualizan
solo en cada login. Si la dan de baja en AD, sus equipos siguen entrando hasta que un admin la
desactiva a mano. NetBird y Netmaker lo cobran; es el punto 4 de la comparativa (aprobado: "dale
con todo", 2026-12-15). Dos partes:

- **4a — Active Directory (este documento implementa esto):** NetLoom consulta el AD cada cierto
  tiempo con la conexión que ya está configurada (Ajustes → Active Directory).
- **4b — SCIM (siguiente):** Entra ID, Okta, JumpCloud, OneLogin y Authentik empujan usuarios y
  grupos a un endpoint SCIM 2.0 de NetLoom. Google Workspace (necesita cuenta de servicio con
  delegación de dominio) queda para después.

## Qué ve el administrador (AD)
Ajustes → Active Directory → **Sincronización**: interruptor, cada cuántos minutos (15–1440,
60 por defecto), "Sincronizar ahora" y el resultado de la última vuelta (hora, creados, grupos
actualizados, desactivados, reactivados, o el error).

## Reglas
- Se leen los miembros (también anidados) de los grupos de AD mapeados y habilitados
  (`ad_group_mappings`). Para cada uno: `sAMAccountName`, si la cuenta está deshabilitada
  (`userAccountControl` bit 2) y sus grupos.
- Persona de AD habilitada que no existe en NetLoom → se crea (`auth_source=ad`, sin contraseña
  local, en la organización de su mapeo), con los grupos de NetLoom de sus mapeos. Igual que el
  login, que sigue funcionando como hasta ahora.
- Persona de NetLoom con `auth_source=ad`:
  - deshabilitada en AD → se desactiva (sesiones revocadas, equipos apagados; igual que
    "Desactivar" en Usuarios).
  - ya no está en ningún grupo mapeado → pierde los grupos mapeados; si "Exigir pertenencia" está
    prendido, además se desactiva.
  - estaba desactivada **por la sincronización** y vuelve a estar habilitada y en un grupo →
    se reactiva con sus equipos. A quien desactivó un admin a mano la sincronización no lo toca.
- Nunca se tocan cuentas locales, superadministradores ni la cuenta `admin`.
- **Freno de seguridad:** si el AD no devuelve a nadie habiendo mapeos, o la vuelta desactivaría a
  más de la mitad de las personas de AD activas (y más de 3), no se aplica nada: queda como error
  y abre la alerta `directory_sync_failed`. "Sincronizar ahora" muestra el mismo freno.
- La corre el nodo líder (bucle de alertas); auditoría `directory.sync` con el resumen, y
  `user.disable`/`user.enable` por persona con `source: "directory_sync"`.

## Cómo
- `ServerConfig`: `ad_sync_enabled`, `ad_sync_interval_minutes`, `ad_sync_last_at`,
  `ad_sync_last_result` (JSON). `User.disabled_by_sync`.
- `directory_sync_service`: `fetch_ad(db) -> list[DirectoryUser]` (LDAP, `memberOf` con
  `1.2.840.113556.1.4.1941` para anidados), `reconcile(db, users, now) -> SyncResult` (puro de
  LDAP, probado), `run(db, now, fetch=fetch_ad)`, `run_if_due(db, now)`.
- API: `GET/PUT /api/system/directory-sync`, `POST /api/system/directory-sync/run` (superadmin,
  como el resto de `/api/system`).

## Fuera de alcance
SCIM (4b), Google Workspace, sincronizar atributos (nombre, email) más allá del usuario.
