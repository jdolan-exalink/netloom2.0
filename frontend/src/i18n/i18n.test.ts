import { afterEach, describe, expect, it, vi } from "vitest";
import en from "./en.json";
import es from "./es.json";
import { LANG_STORAGE_KEY, RESOURCES, resolveInitialLanguage, sections } from "./index";

type Tree = { [k: string]: string | Tree };

function keys(t: Tree, prefix = ""): string[] {
  return Object.entries(t).flatMap(([k, v]) =>
    typeof v === "string" ? [`${prefix}${k}`] : keys(v, `${prefix}${k}.`),
  );
}

describe("translations", () => {
  it("en has exactly the same keys as es", () => {
    expect(keys(en as Tree).sort()).toEqual(keys(es as Tree).sort());
  });

  it("every section file exists in both languages with the same keys", () => {
    const esS = sections("es");
    const enS = sections("en");
    expect(Object.keys(enS).sort()).toEqual(Object.keys(esS).sort());
    for (const name of Object.keys(esS)) {
      expect(keys(enS[name] as Tree).sort(), name).toEqual(keys(esS[name] as Tree).sort());
    }
  });

  it("section files never shadow a key of the main file", () => {
    const clash = Object.keys(sections("es")).filter((n) => n in (es as Tree));
    expect(clash).toEqual([]);
  });

  it("no section translation is empty", () => {
    // (nav.intro.* in the main file is empty on purpose: those pages have no subtitle.)
    for (const lang of ["es", "en"] as const) {
      const flat = (t: Tree, p = ""): [string, string][] =>
        Object.entries(t).flatMap(([k, v]) => (typeof v === "string" ? [[`${p}${k}`, v] as [string, string]] : flat(v, `${p}${k}.`)));
      expect(flat(sections(lang) as Tree).filter(([, v]) => v.trim() === "").map(([k]) => `${lang}:${k}`)).toEqual([]);
    }
  });

  it("both languages load every section", () => {
    expect(Object.keys(RESOURCES.en).sort()).toEqual(Object.keys(RESOURCES.es).sort());
  });

  it("uses the agreed Spanish navigation labels, in order", () => {
    const n = (es as Tree).nav as Tree;
    expect([n.map, n.devices, n.sites, n.people, n.access, n.activity, n.settings]).toEqual([
      "Mapa", "Equipos", "Sitios", "Personas", "Firewall", "Actividad", "Ajustes",
    ]);
  });

  it("uses the glossary for sub-pages", () => {
    const sub = ((es as Tree).nav as Tree).sub as Tree;
    expect(sub.policies).toBe("Reglas");
    expect(sub.ipGroups).toBe("Recursos");
    expect(sub.peers).toBe("Equipos");
  });
});

describe("resolveInitialLanguage", () => {
  afterEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  it("defaults to Spanish", () => {
    expect(resolveInitialLanguage()).toBe("es");
  });

  it("uses a stored supported language", () => {
    localStorage.setItem(LANG_STORAGE_KEY, "en");
    expect(resolveInitialLanguage()).toBe("en");
  });

  it("ignores an unsupported stored language", () => {
    localStorage.setItem(LANG_STORAGE_KEY, "fr");
    expect(resolveInitialLanguage()).toBe("es");
  });

  it("does not throw when storage is unavailable", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    expect(resolveInitialLanguage()).toBe("es");
  });
});
