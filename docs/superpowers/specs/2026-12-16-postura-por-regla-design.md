# Postura por regla — diseño

## Por qué
Hoy la postura es un único ajuste global (`server_config.posture_*`): en modo "enforce" un equipo
que falla queda en cuarentena para todo. NetBird permite checks de postura con nombre,
reutilizables, que cada regla de acceso exige: "Producción pide disco cifrado y antivirus; el wiki
no pide nada". Es lo que falta para llegar a esa paridad.

## Qué ve el administrador
- **Acceso → Postura** conserva los requisitos globales (la base) y suma la sección
  **Checks por regla**: lista con nombre, resumen de requisitos, cuántas reglas lo usan y cuántos
  equipos no lo cumplen; crear/editar (mismos campos que el formulario global: versión mínima por
  plataforma, disco cifrado, antivirus, firewall, administrado por MDM/EDR) y borrar con
  confirmación.
- **Reglas** (grupo → grupo y grupo → recurso) y la celda de la **matriz grupo → red**: un
  selector múltiple "Postura requerida", solo para reglas que permiten.
- **Detalle del equipo**: el resultado de cada check de postura (cumple / no cumple / sin dato y
  por qué).
- **Probar un acceso**: si una regla permitía pero el equipo no cumple un check, lo dice y nombra
  el check.

## Reglas
- `PostureCheck` (por organización, nombre único dentro de ella) con los mismos requisitos y la
  misma semántica que los globales: se evalúa con `posture_service.evaluate` (un adaptador le da
  al check los nombres de atributo de `ServerConfig`; las reglas no se duplican).
- Un check se ata a reglas **allow** de dos tipos: `Policy` y `GroupNetworkAccess` (tablas de
  vínculo muchos-a-muchos con `ON DELETE CASCADE`). Una regla deny nunca lleva checks: pedirlo es
  422 (políticas) o 400 (matriz). **Decisión propia:** si una regla allow pasa a deny (editar la
  política o ciclar la celda en la matriz) sus checks se sueltan solos; queda en la auditoría.
- Compilador (`compile_access`, del que salen AllowedIPs, firewall del hub, mesh, topología y
  "probar un acceso"): un allow con checks vale para un equipo solo si cumple **todos** sus checks.
  Equipos a los que la postura no aplica (`applies(peer)` falso: sitios, servidores, exentos) no se
  evalúan: el allow vale. Un reporte viejo o inexistente no cumple.
- **Decisión propia:** el compilador lee el resultado guardado en el equipo
  (`peers.posture_check_results`, JSON `{"<id>": {"status", "failures"}}`), no evalúa en vivo:
  así no consulta MDM/EDR por cada compilación. Un check sin resultado guardado no se cumple.
- **Decisión propia:** los checks por regla se aplican siempre, sin importar el modo global
  (warn/enforce): el modo habla de la cuarentena global. Con el firewall del hub apagado no se
  aplican reglas y por lo tanto tampoco checks (como hoy).
- La postura global y su cuarentena siguen igual (es la base); los checks por regla se suman.
- Reaplicar: `posture_service.refresh` evalúa también los checks de la organización del equipo; si
  cambian los resultados se guarda, se audita (`device.posture_checks_changed`) y se llama al mismo
  `apply_changes` que usa la cuarentena. Crear/editar/borrar un check o cambiar los checks de una
  regla reevalúa y reaplica permisos.
- La sincronización con MDM/EDR reevalúa también si algún check pide "administrado".

- **Decisión propia (revisión):** Acceso → Postura queda abierta a los administradores de cada
  organización (los checks son por organización); los requisitos globales solo se muestran a las
  cuentas de sistema, porque son del servidor entero. El selector ofrece solo los checks de la
  organización de la regla.
- Un equipo que vuelve después de más de 24 h con el mismo reporte se reevalúa (la barrida lo
  había dejado en "sin dato").
- Solo se reaplican permisos cuando cambia un check que alguna regla pide.

## API (admin, por organización, auditada)
- **Decisión propia:** `/api/posture-checks` (no `/api/v1/...`): las rutas del panel viven bajo
  `/api/` y `/api/v1/` es la API de los clientes.
- `GET /api/posture-checks` → `[{id, org_id, name, description, min_os, disk_encryption,
  antivirus, firewall, managed, rule_count, failing_devices}]`; `POST`, `PATCH /{id}`,
  `DELETE /{id}` (409 con `detail.rules` si hay reglas que lo usan; `?force=true` lo suelta).
- `posture_check_ids` en crear/editar/leer políticas, en `GET/POST /api/groups/{id}/networks` y
  en la matriz (`GET /api/access/matrix` lo trae por celda; `POST /api/access/changes` lo acepta
  por cambio: ausente = se conserva). Los checks tienen que ser de la organización de la regla.
- `POST /api/access/check`: `reason = "posture"` y `via = [{kind: "posture_check", name}]`
  cuando el único allow que tocaba la IP no aplicó por un check.
- Equipos (`PeerResponse`): `posture_checks: [{id, name, status, failures}]`.

## Fuera de alcance
- Provider de Terraform (`netloom_posture_check` y `posture_check_ids` en reglas): siguiente paso.
- Checks por geolocalización, proceso corriendo o rango de IP de origen (NetBird los tiene).
