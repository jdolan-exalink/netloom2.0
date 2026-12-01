import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, resolve } from "node:path";
import { describe, expect, it } from "vitest";

const root = process.cwd();

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((f) => {
    const p = join(dir, f);
    return statSync(p).isDirectory() ? walk(p) : [p];
  });
}

describe("self-hosted assets", () => {
  it("index.html loads no web fonts from a CDN", () => {
    const html = readFileSync(resolve(root, "index.html"), "utf8");
    expect(html).not.toMatch(/fonts\.googleapis\.com|fonts\.gstatic\.com/);
  });

  it("the pre-paint script also sets the mobile status-bar color", () => {
    const html = readFileSync(resolve(root, "index.html"), "utf8");
    expect(html).toContain("theme-color");
  });

  it("no source file uses Material Symbols", () => {
    const offenders = walk(resolve(root, "src"))
      .filter((f) => !f.endsWith(".test.ts"))
      .filter((f) => readFileSync(f, "utf8").includes("material-symbols"));
    expect(offenders).toEqual([]);
  });
});
