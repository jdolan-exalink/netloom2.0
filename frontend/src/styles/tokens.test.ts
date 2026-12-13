import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, resolve } from "node:path";
import { describe, expect, it } from "vitest";

const root = process.cwd();
const css = readFileSync(resolve(root, "src/index.css"), "utf8");

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((f) => {
    const p = join(dir, f);
    if (statSync(p).isDirectory()) return sources(p);
    return /\.tsx?$/.test(p) && !/\.test\.tsx?$/.test(p) ? [p] : [];
  });
}

// Color names from the 1.x design system. Fase 5 replaced every usage with M3 roles.
const LEGACY = [
  "surface-container-lowest", "surface-container-low", "surface-container", "surface-container-high",
  "surface-container-highest", "surface-container-hover", "surface-bright", "surface-variant", "surface-tint",
  "background", "on-background", "primary-fixed", "primary-fixed-dim", "on-primary-fixed", "on-primary-fixed-variant",
  "secondary", "secondary-fixed", "secondary-fixed-dim", "on-secondary", "on-secondary-fixed", "on-secondary-fixed-variant",
  "tertiary", "tertiary-container", "tertiary-fixed", "tertiary-fixed-dim", "on-tertiary", "on-tertiary-container",
  "on-tertiary-fixed", "on-tertiary-fixed-variant", "error", "error-container", "on-error", "on-error-container",
  "inverse-surface", "inverse-on-surface", "inverse-primary", "border", "input", "ring", "foreground", "muted",
  "muted-foreground", "accent", "accent-foreground", "popover", "popover-foreground", "card", "card-foreground",
  "destructive", "destructive-foreground", "primary-foreground", "secondary-foreground",
];
const UTIL = "(?:bg|text|border|ring|from|to|via|fill|stroke|divide|outline|placeholder|accent|caret|decoration|shadow|ring-offset)";

describe("design tokens", () => {
  it("index.css only defines M3 roles (no 1.x aliases left)", () => {
    const leftovers = LEGACY.filter((n) => new RegExp(`--color-${n}:`).test(css));
    expect(leftovers).toEqual([]);
  });

  it("no source file uses a 1.x color name", () => {
    const re = new RegExp(String.raw`\b${UTIL}-(${LEGACY.join("|")})(?![\w-])`, "g");
    const hits = sources(resolve(root, "src")).flatMap((f) =>
      [...readFileSync(f, "utf8").matchAll(re)].map((m) => `${f.replace(root, "")}: ${m[0]}`),
    );
    expect(hits).toEqual([]);
  });

  it("no source file uses the 1.x font families", () => {
    const hits = sources(resolve(root, "src")).filter((f) => /\bfont-(headline|body|label)\b/.test(readFileSync(f, "utf8")));
    expect(hits).toEqual([]);
  });

  it.each(["surface-dim", "surface", "surface-1", "surface-2", "surface-3", "on-surface", "on-surface-variant", "muted-fg",
    "primary", "on-primary", "primary-container", "on-primary-container", "secondary-container", "on-secondary-container",
    "outline", "outline-variant", "success", "warning", "danger", "success-container", "danger-container"])(
    "defines role --color-%s",
    (name) => expect(css).toMatch(new RegExp(`--color-${name}:`)),
  );

  it("ships Dracula and Light, without Ristretto", () => {
    expect(css).toContain('[data-theme="dracula"]');
    expect(css).toContain('[data-theme="light"]');
    expect(css).not.toContain("ristretto");
    expect(css).toMatch(/:root,\s*:root\[data-theme="dracula"\]/);
    expect(css).toContain('--font-sans: "Manrope Variable"');
  });
});

// WCAG 2.x contrast, computed from the hex values each theme block defines.
function themeBlock(selector: string): Record<string, string> {
  const start = css.indexOf(selector);
  const block = css.slice(start, css.indexOf("}", start));
  return Object.fromEntries([...block.matchAll(/--md-([\w-]+):\s*(#[0-9a-fA-F]{6})/g)].map((m) => [m[1], m[2]]));
}
function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

describe("contrast (WCAG AA, 4.5:1)", () => {
  const themes = { dracula: themeBlock(':root[data-theme="dracula"] {'), light: themeBlock(':root[data-theme="light"] {') };
  const pairs: [string, string][] = [
    ["on-success", "success"], ["on-warning", "warning"], ["on-danger", "danger"],
    ["on-surface", "surface-1"], ["on-surface-variant", "surface-1"], ["muted", "surface-1"], ["muted", "surface"],
    ["on-primary", "primary"],
  ];
  it.each(Object.keys(themes))("%s theme text roles pass", (name) => {
    const t = themes[name as keyof typeof themes];
    const failing = pairs.filter(([fg, bg]) => contrast(t[fg], t[bg]) < 4.5).map(([fg, bg]) => `${fg}/${bg}`);
    expect(failing).toEqual([]);
  });

  it("solid status fills never use white text (1.37:1 on Dracula success)", () => {
    const re = /bg-(success|danger|warning)\b[^"'`]*\btext-white\b/g;
    const hits = sources(resolve(root, "src")).flatMap((f) => [...readFileSync(f, "utf8").matchAll(re)].map((m) => `${f.replace(root, "")}: ${m[0]}`));
    expect(hits).toEqual([]);
  });

  it("outline (a border color, 3.25:1) is never used for text", () => {
    const hits = sources(resolve(root, "src")).filter((f) => /\btext-outline\b(?!-)/.test(readFileSync(f, "utf8")));
    expect(hits.map((f) => f.replace(root, ""))).toEqual([]);
  });
});
