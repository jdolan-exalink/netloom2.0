import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, resolve } from "node:path";
import { describe, expect, it } from "vitest";

const root = process.cwd();
const css = readFileSync(resolve(root, "src/index.css"), "utf8");

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((f) => {
    const p = join(dir, f);
    if (statSync(p).isDirectory()) return sources(p);
    return /\.(tsx?|css)$/.test(p) && !p.endsWith(".test.ts") && !p.endsWith(".test.tsx") ? [p] : [];
  });
}

describe("no leftovers from the 1.x design system", () => {
  it("nothing references the removed --c-* variables (inline chart colors went blank)", () => {
    const offenders = sources(resolve(root, "src")).filter((f) => readFileSync(f, "utf8").includes("var(--c-"));
    expect(offenders).toEqual([]);
  });

  it("nothing asks for fonts that are no longer loaded", () => {
    const offenders = sources(resolve(root, "src")).filter((f) => /Space Grotesk|"Inter"/.test(readFileSync(f, "utf8")));
    expect(offenders).toEqual([]);
  });

  it.each(["primary-foreground", "secondary-foreground", "surface-container-hover"])(
    "defines --color-%s used by ui components and pages",
    (name) => {
      expect(css).toMatch(new RegExp(`--color-${name}:`));
    },
  );

  it("full-width fixed bars do not cover the navigation rail / bottom bar", () => {
    const offenders = sources(resolve(root, "src/pages")).filter((f) =>
      /fixed bottom-0 left-0 right-0/.test(readFileSync(f, "utf8")),
    );
    expect(offenders).toEqual([]);
  });
});
