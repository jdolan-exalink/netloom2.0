# NetLoom 3 · Fase 1 (solo pantallas) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reorganizar la navegación en Red / Acceso / Conectividad / Organización y dar página propia a Claves de alta, Postura, DNS e Integraciones, con un alta de equipo que espera la conexión en vivo. Sin cambios de backend.

**Architecture:** El shell ya arma riel (secciones) + panel de contexto (rutas de la sección) desde `components/shell/nav.ts`; se cambia esa tabla y se agregan cuatro rutas. Las páginas nuevas reutilizan componentes existentes (`PostureSettings`, `DnsCard`, `DeviceIntegrations`, formulario y lista de claves sacados de `EnrollDialog`). La espera en vivo es un hook con `refetchInterval` de TanStack Query sobre `/api/enrollment-keys` y `/api/peers`.

**Tech Stack:** React 19, TypeScript, TanStack Query, react-i18next, Tailwind 4 (tokens OpenVMS), Vitest + Testing Library.

**Spec:** `docs/superpowers/specs/2026-12-15-maqueta-paridad-netbird-design.md` y la maqueta https://claude.ai/artifact/MbrvN4YUsXjdAnBVyaSuCd (Fase 1 del análisis de gaps).

## Global Constraints

- Solo frontend: ningún archivo de `backend/` cambia.
- Toda cadena visible va en i18n, español y inglés con las mismas claves (lo verifica `i18n/i18n.test.ts`); textos nuevos de página en `i18n/sections/{es,en}/<archivo>.json`.
- Glosario fijo: peer → equipo, policy → regla, enrollment key → clave de alta, posture → postura.
- Visibilidad igual a hoy: lo que hoy solo ven cuentas con páginas de sistema (postura, integraciones MDM/EDR, SSO, AD) sigue con `access: "system"`.
- Tokens de estilo existentes (`bg-surface-1`, `text-on-surface-variant`, `rounded-m3-*`); íconos lucide-react.
- Ninguna función de hoy se pierde: las rutas viejas siguen funcionando (ver Task 1).

## Review Focus

- Cuenta de organización sin páginas de sistema: no debe ver Postura ni Integraciones en el riel ni poder abrirlas por URL (redirige como hoy `RequireSystem`).
- Enlaces y marcadores viejos (`/gateways` con DNS, `/system/server` con postura): tienen que seguir llevando a algo útil; `/gateways` muestra un aviso con enlace a `/dns`.
- Espera en vivo con el diálogo cerrado o la página abandonada: el sondeo se detiene (nada de `refetchInterval` corriendo sin el componente montado).
- Clave reutilizable que ya tenía usos: "conectado" solo cuando `uses` sube respecto del valor al crearla/abrirla, no por usos viejos.
- Equipo que entra con una clave sin pre-aprobación: el cartel dice "espera aprobación" y enlaza al equipo, no "conectado".

---

### Task 1: Navegación por tareas

**Files:**
- Modify: `frontend/src/components/shell/nav.ts`, `frontend/src/components/shell/BottomNav.tsx`, `frontend/src/App.tsx`
- Modify: `frontend/src/i18n/es.json`, `frontend/src/i18n/en.json` (bloque `nav`)
- Test: `frontend/src/components/shell/shell.test.tsx` (ampliar), nuevo `frontend/src/components/shell/nav.test.ts`

**Interfaces:**
- Produces: `NavSectionId = "network" | "access" | "connectivity" | "organization" | "settings"`; rutas nuevas `/enrollment-keys`, `/posture` (system), `/dns`, `/integrations` (system), que las Tasks 2–5 llenan.

- [ ] **Step 1: Test de la tabla de navegación** (`nav.test.ts`)
  - `NAV_SECTIONS.map(s => s.id)` es `["network","access","connectivity","organization","settings"]`.
  - Rutas por sección, en orden: network `["/", "/peers", "/enrollment-keys"]`; access `["/access","/policies","/ip-groups","/posture"]`; connectivity `["/networks","/routes","/overlays","/gateways","/dns","/sync"]`; organization `["/users","/groups","/logs","/integrations"]`; settings igual que hoy.
  - `sectionForPath("/peers/12").id === "network"`, `sectionForPath("/dns").id === "connectivity"`.
  - `visibleSections({system:false, superadmin:false})` no contiene `/posture` ni `/integrations`.
- [ ] **Step 2: Correr y ver que falla** — `npx vitest run src/components/shell/nav.test.ts` → FAIL.
- [ ] **Step 3: Implementar** la tabla nueva en `nav.ts` (íconos: network `Network`, access `ShieldCheck`, connectivity `Waypoints`, organization `Users`, settings `Settings`); claves i18n `nav.network` "Red"/"Network", `nav.connectivity` "Conectividad"/"Connectivity", `nav.organization` "Organización"/"Organization", `nav.access` pasa a "Acceso"/"Access"; `nav.sub.enrollmentKeys` "Claves de alta"/"Enrollment keys", `nav.sub.posture` "Postura"/"Posture", `nav.sub.dns` "DNS", `nav.sub.integrations` "Integraciones"/"Integrations", `nav.sub.gateways` pasa a "Salida a internet"/"Internet exit", `nav.sub.dashboard` pasa a "Mapa"/"Map". Borrar claves que queden sin uso (`nav.map`, `nav.devices`, `nav.sites`, `nav.people`, `nav.activity`).
  `BottomNav`: `grid-cols-7` → columnas según `sections.length` (`gridTemplateColumns: repeat(n, minmax(0,1fr))` inline).
  `App.tsx`: rutas `/enrollment-keys`, `/dns`, `/posture` (`RequireSystem`), `/integrations` (`RequireSystem`) apuntando a un placeholder mínimo hasta su task.
- [ ] **Step 4: Ajustar tests existentes** que nombran ids viejos (`grep -rn '"devices"\|"sites"\|"people"\|"activity"\|"map"' src --include=*.test.*`) y correr `npx vitest run src/components/shell` → PASS.
- [ ] **Step 5: Commit** — `git commit -m "Navegación por tareas: Red, Acceso, Conectividad, Organización"`

### Task 2: Página de claves de alta

**Files:**
- Create: `frontend/src/pages/enrollment/EnrollKeyForm.tsx`, `frontend/src/pages/enrollment/EnrollKeyList.tsx`, `frontend/src/pages/enrollment/EnrollmentKeysPage.tsx`, `frontend/src/i18n/sections/{es,en}/enrollmentKeys.json`
- Modify: `frontend/src/pages/devices/EnrollDialog.tsx` (usa los dos componentes nuevos), `frontend/src/App.tsx`
- Test: nuevo `frontend/src/pages/enrollment/enrollmentKeys.test.tsx`; `pages/devices/enroll.test.tsx` debe seguir pasando sin cambios de aserciones.

**Interfaces:**
- Produces: `EnrollKeyForm({ onCreated }: { onCreated: (k: EnrollmentKey & { key: string }) => void })` — el formulario y la mutación que hoy viven en `EnrollDialog` (nombre, reutilizable, usos, vencimiento, grupos, red VPN, pre-aprobado). `EnrollKeyList({ keys }: { keys: EnrollmentKey[] })` — la tabla con estado y revocar (con `ConfirmDialog`), que invalida `["enrollment-keys"]`.
- Consumes: `enrollmentApi` (`list`, `create`, `revoke`) tal cual.

- [ ] **Step 1: Test** — con `enrollmentApi.list` mockeado a 2 claves (una `active` reutilizable `uses: 3, max_uses: null`, una `revoked`):
  - la página muestra un `<table>` con las dos, "3 / ∞" en usos y el estado traducido;
  - "Nueva clave" abre el formulario; al crear, se muestra la clave completa una sola vez con `CopyBlock` y los comandos de instalación (`InstallTabs`, que pasa a exportarse);
  - revocar pide confirmación y llama `enrollmentApi.revoke(id)`.
- [ ] **Step 2: Correr y ver que falla.**
- [ ] **Step 3: Implementar** extrayendo de `EnrollDialog` sin cambiar comportamiento; la página: encabezado + intro ("Para equipos sin persona: servidores, routers, kioscos…"), botón "Nueva clave", lista. `EnrollDialog` queda como envoltorio de `EnrollKeyForm` + `InstallTabs` + `EnrollKeyList`.
- [ ] **Step 4: Correr** `npx vitest run src/pages/enrollment src/pages/devices` → PASS.
- [ ] **Step 5: Commit** — `"Claves de alta: página propia"`

### Task 3: El alta espera la conexión

**Files:**
- Create: `frontend/src/pages/enrollment/useJoinWatcher.ts`, `frontend/src/pages/enrollment/JoinWaiter.tsx`
- Modify: `frontend/src/pages/enrollment/EnrollmentKeysPage.tsx`, `frontend/src/pages/devices/EnrollDialog.tsx` (mostrar `JoinWaiter` debajo de los comandos tras crear la clave)
- Test: nuevo `frontend/src/pages/enrollment/joinWatcher.test.tsx`

**Interfaces:**
- Produces: `useJoinWatcher(keyId: number | null, opts?: { intervalMs?: number; timeoutMs?: number }): { state: "waiting" | "joined" | "pending" | "timeout"; peer: Peer | null }`. Defaults: `intervalMs` 3000, `timeoutMs` 900000 (15 min).
- Algoritmo: al empezar guarda `uses` de la clave y los ids de `peersApi.list()`; sondea `enrollmentApi.list()` cada `intervalMs` (query `enabled` solo mientras `state === "waiting"`); cuando `uses` sube, trae equipos y toma el de mayor `id` que no estaba; `approval_status === "pending"` → `"pending"`, si no `"joined"`. Pasado `timeoutMs` → `"timeout"` y deja de sondear.
- `JoinWaiter({ keyId }: { keyId: number })`: "Esperando que el equipo se conecte…" con indicador animado (respeta `motion-reduce`), luego tarjeta con nombre, `assigned_ip` y enlace a `/peers/{id}`; en `"pending"` dice que espera aprobación; en `"timeout"` dice que todavía no se conectó y ofrece "Seguir esperando".

- [ ] **Step 1: Tests** (fake timers, APIs mockeadas):
  - clave con `uses: 2` al empezar; tras dos sondeos `uses: 3` y aparece equipo nuevo id 9 → `state "joined"`, `peer.id === 9`;
  - usos viejos no cuentan: `uses` se queda en 2 → sigue `"waiting"`;
  - equipo nuevo con `approval_status: "pending"` → `"pending"`;
  - pasado `timeoutMs` → `"timeout"` y no hay más llamadas a `enrollmentApi.list`;
  - desmontar el componente detiene las llamadas.
- [ ] **Step 2: Correr y ver que falla.**
- [ ] **Step 3: Implementar** hook y componente; textos en `enrollmentKeys.json` (`join.waiting`, `join.joined`, `join.pending`, `join.timeout`, `join.keepWaiting`, `join.viewDevice`).
- [ ] **Step 4: Correr** `npx vitest run src/pages/enrollment src/pages/devices` → PASS.
- [ ] **Step 5: Commit** — `"Alta: espera en vivo a que el equipo se conecte"`

### Task 4: Postura y DNS con página propia

**Files:**
- Create: `frontend/src/pages/posture/PosturePage.tsx`, `frontend/src/pages/dns/DnsPage.tsx`, `frontend/src/i18n/sections/{es,en}/pages.json` (si no hay un archivo de sección que ya sirva; títulos e intros de Postura y DNS)
- Modify: `frontend/src/pages/settings/ServerPage.tsx` (quita `<PostureSettings />`, deja un enlace "La postura de los equipos ahora está en Acceso → Postura"), `frontend/src/pages/gateways/GatewaysPage.tsx` (exporta `DnsCard`; la página deja de mostrarla y muestra un enlace a `/dns`), `frontend/src/pages/settings/PostureSettings.tsx` (deja de incluir `<DeviceIntegrations />`; pasa a Integraciones en Task 5), `frontend/src/App.tsx`
- Test: `pages/gateways/gateways.test.tsx` (ajustar), nuevo `pages/dns/dns.test.tsx`, nuevo `pages/posture/posture-page.test.tsx`

**Interfaces:**
- Consumes: `PostureSettings` (sin props), `DnsCard` (sin props) y `DnsForwards` tal cual.

- [ ] **Step 1: Tests**: `/dns` renderiza el encabezado "DNS" y la tarjeta de DNS (mismo mock que `gateways.test.tsx`); `/gateways` ya no tiene `#gw-dns` y sí un enlace con `href="/dns"`; `/posture` renderiza `PostureSettings`; `PostureSettings` ya no renderiza la sección de integraciones de equipos.
- [ ] **Step 2: Correr y ver que falla.**
- [ ] **Step 3: Implementar** las dos páginas (encabezado `h1` + intro, mismo patrón que `GatewaysPage`).
- [ ] **Step 4: Correr** `npx vitest run src/pages/gateways src/pages/dns src/pages/posture src/pages/settings` → PASS.
- [ ] **Step 5: Commit** — `"Postura y DNS con página propia"`

### Task 5: Integraciones en un solo lugar

**Files:**
- Create: `frontend/src/pages/integrations/IntegrationsPage.tsx`, `frontend/src/i18n/sections/{es,en}/integrations.json`
- Modify: `frontend/src/App.tsx`
- Test: nuevo `frontend/src/pages/integrations/integrations.test.tsx`

**Interfaces:**
- Consumes: `systemApi.getSso`, `systemApi.getADConfig`, `scimApi.listTokens`, `tokensApi.list`, y `DeviceIntegrations` (embebido completo, como hoy en Servidor).

- [ ] **Step 1: Test** con APIs mockeadas: la página agrupa tarjetas en Identidad (SSO, SCIM, Active Directory), Postura del equipo (bloque `DeviceIntegrations`), Automatización (API y netloomctl, Terraform, Prometheus); cada tarjeta muestra "Conectada"/"Sin configurar" según la API (SSO `enabled`, AD `enabled`, SCIM: hay tokens, API: hay tokens) y un enlace "Configurar" a la página que ya existe (`/system/sso`, `/system/sso` para SCIM, `/system/ad`, `/system/tokens`); Terraform enlaza a `docs/TERRAFORM.md` en GitHub; Prometheus muestra la URL `/metrics`. Una API que falla deja su tarjeta en "Sin datos", no rompe la página.
- [ ] **Step 2: Correr y ver que falla.**
- [ ] **Step 3: Implementar** (las tarjetas son `<section>` con `h3`; nada de lógica de configuración nueva: solo estado y enlace).
- [ ] **Step 4: Correr** `npx vitest run` completo y `npx tsc -b` → PASS sin errores.
- [ ] **Step 5: Commit** — `"Integraciones en un solo lugar"`

### Task 6: Cierre de fase

- [ ] `npx tsc -b && npx vitest run && npx vite build` en verde (Node 22).
- [ ] CHANGELOG: entrada "Sin publicar" con los cinco cambios; ROADMAP: marcar Fase 1 hecha.
- [ ] Revisión de toda la rama por un revisor nuevo; aplicar correcciones en un commit "Fase 1: correcciones de la revisión".
- [ ] PR `feat/netloom3-fase1` → `main`, con capturas o descripción por pantalla y la lista de verificación.
