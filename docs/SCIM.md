# Aprovisionamiento SCIM

NetLoom expone un endpoint SCIM 2.0 para que el proveedor de identidad cree, actualice y dé de
baja personas y grupos. Las personas aprovisionadas entran con el SSO (OIDC), que las encuentra
por email.

## En NetLoom
1. Ajustes → SSO → **Aprovisionamiento SCIM** (superadministrador).
2. Copiá la **URL base** (`https://<panel>/api/scim/v2`).
3. **Crear token SCIM** con un nombre y la organización donde van a quedar las personas. El token
   (`nls_…`) se muestra una sola vez.
4. Cuando lleguen los grupos, vinculá cada uno a un grupo de NetLoom (se vincula solo si hay uno con
   el mismo nombre).

## Entra ID
Enterprise applications → New application → Create your own (non-gallery) → Provisioning →
Automatic. *Tenant URL*: la URL base; *Secret Token*: el token. En *Mappings* dejá `userName`,
`active`, `emails[type eq "work"].value` y `externalId`; asigná usuarios y grupos a la aplicación.

## Okta
Applications → Create App Integration → SAML u OIDC → General → Provisioning: SCIM. *SCIM connector
base URL*: la URL base; *Unique identifier field*: `userName`; *Authentication Mode*: HTTP Header
(Bearer) con el token. Activá *Push New Users*, *Push Profile Updates*, *Push Groups* y
*Deactivate Users*.

## Reglas
- Nunca toca cuentas locales, de AD ni superadministradores; una persona con el mismo usuario que
  una cuenta existente da 409.
- `active=false` o DELETE: desactiva, revoca sesiones y apaga sus equipos. Solo se reactiva a quien
  desactivó SCIM. DELETE deja la cuenta desactivada (con su historial) y la desvincula.
- Los grupos de NetLoom de una persona de SCIM son los vinculados a sus grupos SCIM.
- Soportado: `filter` con `eq` sobre `userName`, `externalId` y `displayName`; paginado; PATCH.
  No soportado: Bulk, sort, ETag.
