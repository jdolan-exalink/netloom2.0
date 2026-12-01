import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { applyTheme, resolveInitialTheme, THEME_IDS, THEME_STORAGE_KEY } from "./theme";

function stubPrefersLight(light: boolean) {
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: q.includes("light") ? light : false,
    media: q,
    addEventListener() {},
    removeEventListener() {},
  }));
}

describe("resolveInitialTheme", () => {
  beforeEach(() => {
    localStorage.clear();
    stubPrefersLight(false);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("offers Dracula and Light only", () => {
    expect(THEME_IDS).toEqual(["dracula", "light"]);
  });

  it("uses a valid stored theme", () => {
    localStorage.setItem(THEME_STORAGE_KEY, "dracula");
    expect(resolveInitialTheme()).toBe("dracula");
  });

  it("migrates the 1.x 'dark' preference to dracula", () => {
    localStorage.setItem("netloom-theme", "dark");
    expect(resolveInitialTheme()).toBe("dracula");
    expect(localStorage.getItem("netloom-theme")).toBeNull();
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("dracula");
  });

  it("migrates the 1.x 'light' preference to light", () => {
    localStorage.setItem("netloom-theme", "light");
    expect(resolveInitialTheme()).toBe("light");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");
  });

  it("falls back to dracula on an invalid or retired stored value", () => {
    localStorage.setItem(THEME_STORAGE_KEY, "blue");
    expect(resolveInitialTheme()).toBe("dracula");
    localStorage.setItem(THEME_STORAGE_KEY, "ristretto");
    expect(resolveInitialTheme()).toBe("dracula");
  });

  it("follows the system preference when nothing is stored", () => {
    stubPrefersLight(true);
    expect(resolveInitialTheme()).toBe("light");
    stubPrefersLight(false);
    expect(resolveInitialTheme()).toBe("dracula");
  });

  it("does not throw when storage is unavailable", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    expect(resolveInitialTheme()).toBe("dracula");
    expect(() => applyTheme("dracula")).not.toThrow();
  });
});

describe("applyTheme", () => {
  it("sets data-theme, theme-color and persists the choice", () => {
    localStorage.clear();
    applyTheme("light");
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(document.head.querySelector<HTMLMetaElement>('meta[name="theme-color"]')?.content).toBe("#f7f7fa");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");
  });
});
