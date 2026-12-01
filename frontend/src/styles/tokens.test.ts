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

  it("ships Dracula (default) and Light, without Ristretto", () => {
    expect(css).toContain('[data-theme="dracula"]');
    expect(css).toContain('[data-theme="light"]');
    expect(css).not.toContain("ristretto");
    expect(css).toMatch(/:root,\s*:root\[data-theme="dracula"\]/);
    expect(css).toContain('--font-sans: "Manrope Variable"');
  });
});
