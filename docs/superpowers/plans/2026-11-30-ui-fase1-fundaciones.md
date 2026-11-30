# NetLoom 2.0 UI — Fase 1: Fundaciones — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move the frontend to Tailwind 4 with OpenVMS tokens/themes, local fonts, lucide icons, Spanish-first i18n and the OpenVMS shell (icon rail + context panel + rounded workspace), with every existing page still working inside it.

**Architecture:** CSS-first Tailwind 4 (`@tailwindcss/vite`, tokens in `src/index.css` via `@theme`, themes by `data-theme` on `<html>`), a small `lib/theme.ts` + `ThemeProvider` ported from OpenVMS, `react-i18next` with `es`/`en` JSON, and a new `components/shell/` that replaces `components/layout/`. Old pages are not redesigned in this phase; legacy color names stay aliased so they render with the new palette.

**Tech Stack:** React 19, Vite 6, TypeScript 5.7, Tailwind 4, lucide-react, react-i18next, @fontsource-variable/manrope, @fontsource/ibm-plex-mono, Vitest + Testing Library + jsdom.

**Spec:** `docs/superpowers/specs/2026-11-30-ui-redesign-design.md` (§5.1 shell, §5.2 tokens, §5.5 i18n, §7 fase 1). Visual reference: OpenVMS `apps/web/src/index.css`, `lib/theme.ts`, `components/AppShell.tsx` (local copy `D:\DEVs\OpenVMS`, read-only).

## Global Constraints

- Work on branch `feat/ui-fase1` from `main`; one PR for the whole phase.
- Themes: `ristretto` (default), `dracula`, `light`; values copied verbatim from OpenVMS `index.css` (`--md-*` roles, all three blocks).
- Fonts: Manrope Variable (sans) and IBM Plex Mono (mono) from npm `@fontsource*` packages. **No Google Fonts or any CDN** in `index.html` (self-hosted product, no external calls).
- Icons: `lucide-react` only; Material Symbols removed.
- Default language `es`; `en` must have every key `es` has. UI copy uses the glossary: peer → **equipo**, branch office → **sitio**, network LAN → **red del sitio**, policy → **regla**, IP group → **recurso**, allow/deny → **permitido/bloqueado**.
- Navigation (exact order, labels in `es`): Mapa, Equipos, Sitios, Personas, Accesos, Actividad, Ajustes.
- Existing URLs keep working (`/`, `/peers`, `/networks`, `/routes`, `/ip-groups`, `/users`, `/groups`, `/policies`, `/logs`, `/system`).
- Touch targets ≥ 44 px; text contrast ≥ 4.5:1 in all three themes.
- Storage keys: theme `netloom.theme`, language `netloom.lang`, rail/context collapse `netloom.contextCollapsed`. Every `localStorage` access wrapped in try/catch.

## Review Focus

1. **Existing users' saved theme**: `localStorage["netloom-theme"]` = `"dark"` must become `ristretto`, `"light"` → `light`, applied before first paint (no flash). → test in Task 3.
2. **Storage unavailable** (private mode / blocked): theme and language fall back to defaults without throwing. → tests in Tasks 3 and 4.
3. **Deep link to an old route** (`/ip-groups`, `/groups`, `/routes`): the right rail item is active and the context panel shows its sibling pages. → test in Task 5.
4. **Phone width** (< 768 px): rail is replaced by a bottom bar; no horizontal page scroll. → test in Task 5 + screenshot check in Task 6.
5. **Old pages using legacy color names** (`bg-surface-container`, `text-on-surface-variant`, `bg-muted`, `bg-secondary`, `border-input`…) still get a color. → guard test in Task 2.

---

### Task 1: Frontend test harness

**Files:**
- Modify: `frontend/package.json` (devDeps + scripts)
- Create: `frontend/vitest.config.ts`, `frontend/src/test/setup.ts`, `frontend/src/test/smoke.test.ts`
- Modify: `.github/workflows/*` only if a workflow exists (none today: skip)

**Interfaces:**
- Produces: `npm test` (vitest run), `npm run typecheck` (`tsc -b --noEmit` equivalent), jsdom environment, `@testing-library/jest-dom` matchers, `@` alias resolved in tests.

- [ ] **Step 1:** Add devDependencies `vitest`, `@testing-library/react`, `@testing-library/jest-dom`, `@testing-library/user-event`, `jsdom`; scripts `"test": "vitest run"`, `"typecheck": "tsc -b"`.
- [ ] **Step 2:** `vitest.config.ts` merges `vite.config.ts`, `environment: "jsdom"`, `setupFiles: ["src/test/setup.ts"]`; setup imports `@testing-library/jest-dom/vitest`.
- [ ] **Step 3:** Write `smoke.test.ts`: `expect(1 + 1).toBe(2)` and renders `<span>hola</span>` asserting `getByText("hola")` is in the document.
- [ ] **Step 4:** Run `npm test` → 1 file, 2 passed. Run `npm run build` → still succeeds.
- [ ] **Step 5:** Commit `chore(frontend): add vitest + testing library`.

### Task 2: Tailwind 4 + OpenVMS tokens

**Files:**
- Delete: `frontend/tailwind.config.ts`, `frontend/postcss.config.js`; remove `autoprefixer`, `postcss`, `tailwindcss@3` from devDeps
- Modify: `frontend/package.json` (add `tailwindcss@^4`, `@tailwindcss/vite@^4`), `frontend/vite.config.ts` (add `tailwindcss()` plugin)
- Rewrite: `frontend/src/index.css`
- Modify: `frontend/src/components/ui/*.tsx` only where Tailwind 4 renamed utilities (`shadow-sm`→`shadow-xs`, `rounded`→`rounded-sm`, `outline-none`→`outline-hidden`, `ring`→`ring-3`; run `npx @tailwindcss/upgrade` on a clean tree first and review its diff)
- Test: `frontend/src/styles/tokens.test.ts`

**Interfaces:**
- Produces (CSS utilities new code must use): `bg-surface-dim`, `bg-surface`, `bg-surface-1/2/3`, `text-on-surface`, `text-on-surface-variant`, `text-muted-fg` (= `--md-muted`), `border-outline`, `border-outline-variant`, `bg-primary`, `text-on-primary`, `bg-primary-container`, `text-on-primary-container`, `bg-secondary-container`, `text-on-secondary-container`, `text-success|warning|danger` (+ `bg-*/15` tints), `rounded-m3-xs|sm|md|lg|xl|2xl`, `font-sans` (Manrope), `font-mono` (IBM Plex Mono), variant `light:`.
- Legacy aliases (for old pages only, removed in fase 5): every color key of the old `tailwind.config.ts` keeps its **old meaning**, pointed at the closest `--md-*` role. Conflicting names keep the old meaning: `secondary` = `--md-on-surface-variant` (it was muted text), `accent` = `--md-surface-2`, `muted` = `--md-surface-2`, `muted-foreground` = `--md-on-surface-variant`, `background` = `--md-surface-dim`, `foreground` = `--md-on-surface`, `card`/`popover` = `--md-surface-1`, `border`/`input` = `--md-outline-variant`, `ring` = `--md-primary`, `error*` → `--md-danger` family, `tertiary*` → `--md-success` family. Font families `font-headline`, `font-body`, `font-label` → Manrope.

- [ ] **Step 1: Write the failing guard test** `tokens.test.ts`: read `src/index.css` as text; for each name in `LEGACY_COLORS` (every top-level color key of the old config + `border input ring foreground muted muted-foreground accent accent-foreground popover popover-foreground card card-foreground`) assert the CSS contains `--color-<name>:`; assert it contains `[data-theme="dracula"]`, `[data-theme="light"]`, `--md-primary: #f38d70` and `--font-sans: "Manrope Variable"`.
- [ ] **Step 2:** `npm test` → FAIL (old CSS has none of these).
- [ ] **Step 3:** Rewrite `index.css`: `@import "tailwindcss";`, `@custom-variant light (...)` as OpenVMS, `@theme { fonts, M3 role colors, m3 radii, legacy aliases }`, the three theme blocks verbatim from OpenVMS, `:root` = ristretto fallback, `body { @apply bg-surface-dim text-on-surface font-sans antialiased; }`. Keep any non-color rules from the old file that pages still use (`content-transition`, scrollbar styles) — grep usages before deleting.
- [ ] **Step 4:** Swap toolchain (deps, `vite.config.ts`), run the upgrade tool, review `components/ui/*` diff.
- [ ] **Step 5:** `npm test` → PASS; `npm run build` → succeeds; `grep -c "bg-surface-container" ../backend/static/assets/*.css` ≥ 1.
- [ ] **Step 6:** Commit `feat(ui): migrate to Tailwind 4 with OpenVMS tokens and themes`.

### Task 3: Theme system (3 themes, legacy migration)

**Files:**
- Create: `frontend/src/lib/theme.ts`, `frontend/src/lib/theme.test.ts`
- Rewrite: `frontend/src/contexts/ThemeContext.tsx`
- Modify: `frontend/index.html` (inline pre-paint script), `frontend/src/components/ui/theme-toggle.tsx` (becomes `ThemePicker`, 3 options)

**Interfaces:**
- Produces: `type ThemeId = "ristretto" | "dracula" | "light"`; `THEME_IDS`; `resolveInitialTheme(): ThemeId`; `applyTheme(id: ThemeId): void` (sets `document.documentElement.dataset.theme`, `<meta name="theme-color">`, persists to `netloom.theme`); `useTheme(): { theme: ThemeId; setTheme(id: ThemeId): void }`; `<ThemePicker compact?: boolean />`.

- [ ] **Step 1: Failing tests** in `theme.test.ts`:
  - `netloom.theme="dracula"` → `resolveInitialTheme()` = `"dracula"`.
  - nothing in `netloom.theme`, legacy `netloom-theme="dark"` → `"ristretto"`; legacy `"light"` → `"light"`; after resolving, legacy key removed and `netloom.theme` written.
  - invalid stored value `"blue"` → `"ristretto"`.
  - nothing stored + `matchMedia("(prefers-color-scheme: light)")` true → `"light"`; false → `"ristretto"`.
  - `localStorage.getItem` throws → `"ristretto"` and no exception.
  - `applyTheme("light")` → `document.documentElement.dataset.theme === "light"` and meta theme-color `#f7f7fa`.
- [ ] **Step 2:** `npm test -- theme` → FAIL.
- [ ] **Step 3:** Implement `theme.ts` (port of OpenVMS `lib/theme.ts`, surfaces: ristretto `#2c2525`, dracula `#282a36`, light `#f7f7fa`) and the provider; add the inline script in `index.html` that runs the same resolution logic before React mounts (no flash).
- [ ] **Step 4:** `npm test` → PASS.
- [ ] **Step 5:** Commit `feat(ui): ristretto/dracula/light themes with legacy preference migration`.

### Task 4: Local fonts, lucide icons, i18n

**Files:**
- Modify: `frontend/index.html` (remove the 3 Google Fonts `<link>`s), `frontend/src/main.tsx` (import `@fontsource-variable/manrope`, `@fontsource/ibm-plex-mono/400.css`, `/500.css`, and `./i18n`)
- Modify: the 5 files using `material-symbols-outlined` (18 icons: LoginForm, Sidebar, PeersPage, SystemPage, index.css) → lucide components
- Create: `frontend/src/i18n/index.ts`, `frontend/src/i18n/es.json`, `frontend/src/i18n/en.json`, `frontend/src/i18n/i18n.test.ts`, `frontend/src/test/no-external-assets.test.ts`

**Interfaces:**
- Produces: `initI18n(): i18n` (called once from `main.tsx`); `setLanguage(lang: "es" | "en"): void` (persists `netloom.lang`); keys used by Task 5: `nav.map`, `nav.devices`, `nav.sites`, `nav.people`, `nav.access`, `nav.activity`, `nav.settings`, `nav.sub.<route>` for every old route, `user.theme`, `user.language`, `user.changePassword`, `user.logout`, `theme.ristretto|dracula|light`, `common.skipToContent`.

- [ ] **Step 1: Failing tests:**
  - `i18n.test.ts`: every key path in `es.json` exists in `en.json` and vice versa; `es` `nav.*` equals exactly `Mapa, Equipos, Sitios, Personas, Accesos, Actividad, Ajustes`; stored `netloom.lang="fr"` → language `es`; `localStorage` throwing → `es`.
  - `no-external-assets.test.ts`: `index.html` contains no `fonts.googleapis.com` / `fonts.gstatic.com`; no file under `src/` contains `material-symbols`.
- [ ] **Step 2:** `npm test` → FAIL.
- [ ] **Step 3:** Add deps (`react-i18next`, `i18next`, `@fontsource-variable/manrope`, `@fontsource/ibm-plex-mono`), implement `i18n/index.ts` (fallback `es`, `escapeValue: false`), write both JSON files, replace icons, remove CDN links.
- [ ] **Step 4:** `npm test` → PASS; `npm run build` → succeeds and `backend/static/assets` contains `.woff2` files.
- [ ] **Step 5:** Commit `feat(ui): self-hosted Manrope/Plex Mono, lucide icons, es/en i18n`.

### Task 5: OpenVMS shell (rail, context panel, workspace, user menu)

**Files:**
- Create: `frontend/src/components/shell/nav.ts`, `AppShell.tsx`, `NavRail.tsx`, `BottomNav.tsx`, `ContextPanel.tsx`, `UserMenu.tsx`, `shell.test.tsx`
- Modify: `frontend/src/App.tsx` (layout route uses `AppShell`)
- Delete: `frontend/src/components/layout/{AppLayout,Sidebar,Header}.tsx`, `frontend/src/contexts/SidebarContext.tsx`

**Interfaces:**
- Consumes: `useTheme`, `ThemePicker` (Task 3); `setLanguage`, nav keys (Task 4).
- Produces: `NAV_SECTIONS: NavSection[]` where `type NavSection = { id: "map"|"devices"|"sites"|"people"|"access"|"activity"|"settings"; labelKey: string; icon: LucideIcon; routes: { path: string; labelKey: string }[] }`; `sectionForPath(pathname: string): NavSection`; `<AppShell>` renders `<Outlet/>`.

Section → routes (first route = rail link target): map `["/"]`; devices `["/peers"]`; sites `["/networks", "/routes"]`; people `["/users", "/groups"]`; access `["/policies", "/ip-groups"]`; activity `["/logs"]`; settings `["/system"]`. Icons: `Network`, `Laptop`, `Building2`, `Users`, `ShieldCheck`, `Activity`, `Settings`.

Layout (as OpenVMS `AppShell`): root `flex bg-surface-dim`; rail 72 px (`--rail-w: 4.5rem`), item = 56×32 pill (`bg-primary-container` when active) + 11 px label, `aria-current="page"` on the active one; context panel `bg-surface border-r border-outline-variant`, shown only when the section has >1 route, collapsible (state in `netloom.contextCollapsed`); `<main>` `rounded-m3-2xl bg-surface m-3 ml-0 px-8 pt-6`; skip link "Saltar al contenido". Below 768 px: rail hidden, `BottomNav` fixed at bottom with the same 7 items (icons + labels), context panel becomes a horizontal pill row at the top of `<main>`. `UserMenu` (top-right of `<main>`): account name, language (Español/English), `ThemePicker`, change password, logout (existing `AuthContext.logout`).

- [ ] **Step 1: Failing tests** `shell.test.tsx` (render `AppShell` in `MemoryRouter` with a stub page):
  - rail shows 7 links with names `Mapa … Ajustes` in order.
  - at `/ip-groups`: "Accesos" has `aria-current="page"`; context panel has links "Reglas" (`/policies`) and "Recursos" (`/ip-groups`), the latter current.
  - at `/peers`: no context panel rendered.
  - `sectionForPath("/routes").id === "sites"`; unknown path `/nope` → `"map"`.
  - choosing "Dracula" in `UserMenu` sets `document.documentElement.dataset.theme` to `"dracula"`; choosing "English" changes rail label "Equipos" → "Devices".
  - with `window.innerWidth = 375` (and `matchMedia` stub for `(width < 48rem)`), the bottom nav is rendered and the rail is not.
- [ ] **Step 2:** `npm test -- shell` → FAIL.
- [ ] **Step 3:** Implement the shell components and wire `App.tsx`; delete the old layout files and fix imports.
- [ ] **Step 4:** `npm test` → all PASS; `npm run typecheck` and `npm run build` → succeed.
- [ ] **Step 5:** Commit `feat(ui): OpenVMS-style shell with 7-section navigation`.

### Task 6: End-to-end check, screenshots and PR

**Files:** none new (screenshots go in the PR description, not the repo).

- [ ] **Step 1:** Start the backend in a `python:3.12-slim` container on port 7777 (schema via `Base.metadata.create_all` + `alembic stamp head` + `create_admin_user/create_server_config` until the migration bug is fixed) and `npm run dev` with the existing `/api` proxy.
- [ ] **Step 2:** With Playwright (pre-installed Chromium), log in, visit all 10 old routes in each theme at 1440×900 and at 375×812; capture screenshots at `deviceScaleFactor: 2`. Pass criteria: no console errors, no page with unstyled (transparent/black-on-black) text, no horizontal scroll at 375 px, active rail item correct on each route.
- [ ] **Step 3:** Run `npm test`, `npm run typecheck`, `npm run build`, and `cd backend && pytest` → all green.
- [ ] **Step 4:** Push `feat/ui-fase1`, open a draft PR against `main` with the screenshots (3 themes × desktop/phone for Mapa, Equipos, Accesos) and the test output.
