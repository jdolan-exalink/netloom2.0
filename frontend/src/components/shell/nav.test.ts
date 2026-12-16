import { describe, expect, it } from "vitest";
import { NAV_SECTIONS, sectionForPath, visibleSections } from "./nav";

describe("navigation by task", () => {
  it("has six sections in rail order", () => {
    expect(NAV_SECTIONS.map((s) => s.id)).toEqual(["map", "devices", "access", "networks", "manage", "settings"]);
  });

  it("gives enrollment keys, posture, DNS and integrations a page of their own", () => {
    const paths = Object.fromEntries(NAV_SECTIONS.map((s) => [s.id, s.routes.map((r) => r.path)]));
    expect(paths.map).toEqual(["/"]);
    expect(paths.devices).toEqual(["/peers", "/enrollment-keys"]);
    expect(paths.access).toEqual(["/access", "/policies", "/ip-groups", "/posture"]);
    expect(paths.networks).toEqual(["/networks", "/routes", "/overlays", "/gateways", "/dns", "/sync"]);
    expect(paths.manage).toEqual(["/users", "/groups", "/logs", "/integrations", "/downloads"]);
  });

  it("finds the section of deep links", () => {
    expect(sectionForPath("/peers/12").id).toBe("devices");
    expect(sectionForPath("/dns").id).toBe("networks");
    expect(sectionForPath("/posture").id).toBe("access");
  });

  it("keeps integrations for accounts with system pages; posture is for every admin", () => {
    const all = visibleSections({ system: false, superadmin: false }).flatMap((s) => s.routes.map((r) => r.path));
    expect(all).toContain("/posture"); // per-rule checks are per organization
    expect(all).not.toContain("/integrations");
    expect(all).toContain("/enrollment-keys");
    expect(all).toContain("/dns");
  });
});
