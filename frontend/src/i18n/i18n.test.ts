import { afterEach, describe, expect, it, vi } from "vitest";
import en from "./en.json";
import es from "./es.json";
import { LANG_STORAGE_KEY, resolveInitialLanguage } from "./index";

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
