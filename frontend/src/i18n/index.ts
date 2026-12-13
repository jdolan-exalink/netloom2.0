/// <reference types="vite/client" />
import i18n from "i18next";
import { initReactI18next } from "react-i18next";
import en from "./en.json";
import es from "./es.json";

type Tree = { [k: string]: string | Tree };

/**
 * Per-section files: sections/<lang>/<name>.json is served as the top-level key <name>,
 * so t("settings.backup.title") reads sections/es/settings.json → backup.title.
 * Keeps each page's strings in its own file (no merge conflicts on one giant JSON).
 */
const sectionFiles = import.meta.glob<Tree>("./sections/*/*.json", { eager: true, import: "default" });

export function sections(lang: string): Record<string, Tree> {
  const out: Record<string, Tree> = {};
  for (const [path, tree] of Object.entries(sectionFiles)) {
    const m = path.match(/\.\/sections\/([^/]+)\/([^/]+)\.json$/);
    if (m && m[1] === lang) out[m[2]] = tree;
  }
  return out;
}

export const RESOURCES = {
  es: { ...(es as Tree), ...sections("es") },
  en: { ...(en as Tree), ...sections("en") },
};

export type Language = "es" | "en";
export const LANGUAGES: readonly Language[] = ["es", "en"];
export const LANG_STORAGE_KEY = "netloom.lang";

export function resolveInitialLanguage(): Language {
  try {
    const stored = localStorage.getItem(LANG_STORAGE_KEY);
    if (stored && (LANGUAGES as readonly string[]).includes(stored)) return stored as Language;
  } catch {
    /* storage blocked */
  }
  return "es";
}

export function initI18n() {
  if (!i18n.isInitialized) {
    void i18n.use(initReactI18next).init({
      resources: { es: { translation: RESOURCES.es }, en: { translation: RESOURCES.en } },
      lng: resolveInitialLanguage(),
      fallbackLng: "es",
      interpolation: { escapeValue: false },
    });
    document.documentElement.lang = i18n.language;
  }
  return i18n;
}

export function setLanguage(lang: Language): void {
  void i18n.changeLanguage(lang);
  document.documentElement.lang = lang;
  try {
    localStorage.setItem(LANG_STORAGE_KEY, lang);
  } catch {
    /* storage blocked */
  }
}
