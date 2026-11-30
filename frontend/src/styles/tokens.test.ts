import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

const css = readFileSync(resolve(process.cwd(), "src/index.css"), "utf8");

// Every color name the old tailwind.config.ts defined: old pages still use them until fase 5.
const LEGACY_COLORS = [
  "surface-dim", "surface-container-lowest", "surface-container-low", "surface-container",
  "surface-container-high", "surface-container-highest", "surface-bright", "surface-variant",
  "surface-tint", "background", "on-background", "on-surface", "on-surface-variant", "primary",
  "primary-container", "primary-fixed", "primary-fixed-dim", "on-primary", "on-primary-container",
  "on-primary-fixed", "on-primary-fixed-variant", "secondary", "secondary-container", "secondary-fixed",
  "secondary-fixed-dim", "on-secondary", "on-secondary-container", "on-secondary-fixed",
  "on-secondary-fixed-variant", "tertiary", "tertiary-container", "tertiary-fixed", "tertiary-fixed-dim",
  "on-tertiary", "on-tertiary-container", "on-tertiary-fixed", "on-tertiary-fixed-variant", "error",
  "error-container", "on-error", "on-error-container", "outline", "outline-variant", "inverse-surface",
  "inverse-on-surface", "inverse-primary",
  "border", "input", "ring", "foreground", "muted", "muted-foreground", "accent", "accent-foreground",
  "popover", "popover-foreground", "card", "card-foreground",
];

// Role utilities new code uses (spec §5.2).
const ROLE_COLORS = [
  "surface", "surface-1", "surface-2", "surface-3", "muted-fg", "success", "warning", "danger",
];

describe("index.css design tokens", () => {
  it.each([...LEGACY_COLORS, ...ROLE_COLORS])("defines --color-%s", (name) => {
    expect(css).toMatch(new RegExp(`--color-${name}:`));
  });

  it("uses Tailwind 4 CSS-first config", () => {
    expect(css).toContain('@import "tailwindcss"');
  });

  it("ships the three OpenVMS themes", () => {
    expect(css).toContain('[data-theme="dracula"]');
    expect(css).toContain('[data-theme="light"]');
    expect(css).toContain("--md-primary: #f38d70");
  });

  it("uses Manrope as the sans font", () => {
    expect(css).toContain('--font-sans: "Manrope Variable"');
  });
});
