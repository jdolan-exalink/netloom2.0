import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { applyTheme, resolveInitialTheme, THEME_DEFAULT_VERSION, THEME_IDS, THEME_STORAGE_KEY, THEME_VERSION_KEY } from "./theme";

describe("resolveInitialTheme", () => {
  beforeEach(() => {
    localStorage.clear();
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("offers Dracula and Light only", () => {
    expect(THEME_IDS).toEqual(["dracula", "light"]);
  });

  it("uses a valid stored theme", () => {
    // Once the one-time migration has run, an explicit choice always wins.
    localStorage.setItem(THEME_VERSION_KEY, THEME_DEFAULT_VERSION);
    localStorage.setItem(THEME_STORAGE_KEY, "dracula");
    expect(resolveInitialTheme()).toBe("dracula");
  });

  it("drops the old auto-persisted default once", () => {
    // v1 wrote whatever was applied on mount, so "dracula" was stored for everyone.
    localStorage.setItem(THEME_STORAGE_KEY, "dracula");
    expect(resolveInitialTheme()).toBe("light");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBeNull();
    expect(localStorage.getItem(THEME_VERSION_KEY)).toBe(THEME_DEFAULT_VERSION);
    // A choice made afterwards is kept.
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

  it("falls back to light on an invalid or retired stored value", () => {
    localStorage.setItem(THEME_STORAGE_KEY, "blue");
    expect(resolveInitialTheme()).toBe("light");
    localStorage.setItem(THEME_STORAGE_KEY, "ristretto");
    expect(resolveInitialTheme()).toBe("light");
  });

  it("defaults to light when nothing is stored", () => {
    expect(resolveInitialTheme()).toBe("light");
  });

  it("does not throw when storage is unavailable", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    expect(resolveInitialTheme()).toBe("light");
    expect(() => applyTheme("light")).not.toThrow();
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
