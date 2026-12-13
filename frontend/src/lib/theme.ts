// Theme handling, ported from OpenVMS (apps/web/src/lib/theme.ts).
// The same resolution logic runs inline in index.html before React mounts, so keep both in sync.

export type ThemeId = "dracula" | "light";

export const THEME_STORAGE_KEY = "netloom.theme";
/** NetLoom 1.x stored "dark" | "light" here. */
export const LEGACY_THEME_STORAGE_KEY = "netloom-theme";
export const THEME_IDS: readonly ThemeId[] = ["dracula", "light"];
/** Light unless the user picked something else. */
export const DEFAULT_THEME: ThemeId = "light";

/** Surface color per theme; mirrors --md-surface and feeds <meta name="theme-color">. */
const THEME_SURFACE: Record<ThemeId, string> = {
  dracula: "#282a36",
  light: "#f7f7fa",
};

/**
 * Preview palette per theme (surface, primary, secondary, tertiary).
 * Mirrors index.css so the picker can show the combination instead of the name.
 */
export const THEME_PALETTE: Record<ThemeId, readonly string[]> = {
  dracula: ["#282a36", "#bd93f9", "#8be9fd", "#ff79c6"],
  light: ["#f7f7fa", "#3352c9", "#006a6a", "#7a4fa8"],
};

export function isThemeId(value: unknown): value is ThemeId {
  return typeof value === "string" && (THEME_IDS as readonly string[]).includes(value);
}

function read(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function write(key: string, value: string | null): void {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {
    /* storage blocked: the choice just isn't remembered */
  }
}

/**
 * Stored valid id wins; a 1.x preference is migrated once; otherwise the light default applies.
 *
 * v1 persisted whatever was applied on mount, so a stored "dracula" may just be the old
 * default rather than a real choice. That value is dropped once, so the new default wins.
 */
export const THEME_DEFAULT_VERSION = "2";
export const THEME_VERSION_KEY = "netloom.theme.v";

function migrateOldDefault(): void {
  try {
    if (localStorage.getItem(THEME_VERSION_KEY) === THEME_DEFAULT_VERSION) return;
    localStorage.setItem(THEME_VERSION_KEY, THEME_DEFAULT_VERSION);
    if (localStorage.getItem(THEME_STORAGE_KEY) === "dracula") {
      localStorage.removeItem(THEME_STORAGE_KEY);
    }
  } catch {
    /* storage blocked: nothing to migrate */
  }
}

export function resolveInitialTheme(): ThemeId {
  migrateOldDefault();
  const stored = read(THEME_STORAGE_KEY);
  if (isThemeId(stored)) return stored;
  if (stored) {
    // Unknown or retired value (e.g. "ristretto" from the 2.0 previews).
    write(THEME_STORAGE_KEY, DEFAULT_THEME);
    return DEFAULT_THEME;
  }

  const legacy = read(LEGACY_THEME_STORAGE_KEY);
  if (legacy) {
    // A 1.x "dark" choice still means the dark palette.
    const migrated: ThemeId = legacy === "light" ? "light" : "dracula";
    write(THEME_STORAGE_KEY, migrated);
    write(LEGACY_THEME_STORAGE_KEY, null);
    return migrated;
  }
  return DEFAULT_THEME;
}

/** Paint the theme. `persist` is false on mount so the default is never written as a choice. */
export function applyTheme(id: ThemeId, persist = true): void {
  const root = document.documentElement;
  root.dataset.theme = id;
  let meta = document.head.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
  if (!meta) {
    meta = document.createElement("meta");
    meta.name = "theme-color";
    document.head.appendChild(meta);
  }
  meta.content = THEME_SURFACE[id];
  if (persist) write(THEME_STORAGE_KEY, id);
}
