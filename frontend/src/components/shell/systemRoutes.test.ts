/// <reference types="vite/client" />
import { describe, expect, it } from "vitest";
import appSource from "@/App.tsx?raw";
import { NAV_SECTIONS } from "./nav";

describe("system pages", () => {
  it("every route the menu keeps for system accounts is guarded in App.tsx too", () => {
    const system = NAV_SECTIONS.flatMap((s) => s.routes).filter((r) => r.access);
    expect(system.map((r) => r.path)).toEqual(expect.arrayContaining(["/integrations"]));
    for (const r of system) {
      const line = appSource.split("\n").find((l) => l.includes(`path="${r.path}"`));
      expect(line, r.path).toBeDefined();
      expect(line, r.path).toMatch(/element=\{<RequireSystem( superadmin)?>/);
    }
  });

  it("posture is open to organization admins (per-rule checks are per organization)", () => {
    const line = appSource.split("\n").find((l) => l.includes('path="/posture"'));
    expect(line).toBeDefined();
    expect(line).not.toMatch(/RequireSystem/);
  });
});
