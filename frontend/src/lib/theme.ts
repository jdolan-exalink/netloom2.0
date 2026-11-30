// Theme handling, ported from OpenVMS (apps/web/src/lib/theme.ts).
// The same resolution logic runs inline in index.html before React mounts, so keep both in sync.

export type ThemeId = "ristretto" | "dracula" | "light";

export const THEME_STORAGE_KEY = "netloom.theme";
/** NetLoom 1.x stored "dark" | "light" here. */
export const LEGACY_THEME_STORAGE_KEY = "netloom-theme";
export const THEME_IDS: readonly ThemeId[] = ["ristretto", "dracula", "light"];

/** Surface color per theme; mirrors --md-surface and feeds <meta name="theme-color">. */
const THEME_SURFACE: Record<ThemeId, string> = {
  ristretto: "#2c2525",
  dracula: "#282a36",
  light: "#f7f7fa",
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

function systemPrefersLight(): boolean {
  try {
    return typeof window.matchMedia === "function" && window.matchMedia("(prefers-color-scheme: light)").matches;
  } catch {
    return false;
  }
}

/** Stored valid id wins; a 1.x preference is migrated once; otherwise the system preference decides. */
export function resolveInitialTheme(): ThemeId {
  const stored = read(THEME_STORAGE_KEY);
  if (isThemeId(stored)) return stored;
  if (stored) return "ristretto";

  const legacy = read(LEGACY_THEME_STORAGE_KEY);
  if (legacy) {
    const migrated: ThemeId = legacy === "light" ? "light" : "ristretto";
    write(THEME_STORAGE_KEY, migrated);
    write(LEGACY_THEME_STORAGE_KEY, null);
    return migrated;
  }
  return systemPrefersLight() ? "light" : "ristretto";
}

export function applyTheme(id: ThemeId): void {
  const root = document.documentElement;
  root.dataset.theme = id;
  let meta = document.head.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
  if (!meta) {
    meta = document.createElement("meta");
    meta.name = "theme-color";
    document.head.appendChild(meta);
  }
  meta.content = THEME_SURFACE[id];
  write(THEME_STORAGE_KEY, id);
}
