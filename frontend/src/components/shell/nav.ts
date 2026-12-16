import { Laptop, Map as MapIcon, Settings, ShieldCheck, Users, Waypoints, type LucideIcon } from "lucide-react";

export type NavSectionId = "map" | "devices" | "access" | "networks" | "manage" | "settings";

export interface NavRoute {
  path: string;
  labelKey: string;
  /** 1.x pages without their own header get a title + intro from the shell. */
  shellTitle?: boolean;
  /**
   * system: global pages (server, backups, SSO…) hidden from organization admins.
   * superadmin: only for an account the server marks is_superadmin (Organizations).
   */
  access?: "system" | "superadmin";
}

export interface NavSection {
  id: NavSectionId;
  labelKey: string;
  icon: LucideIcon;
  /** The first route is where the rail link points. */
  routes: NavRoute[];
}

const LEGACY = new Set(["/networks", "/routes", "/sync", "/groups", "/policies", "/ip-groups", "/logs",
  "/system", "/system/server", "/system/backup", "/system/ad", "/system/sso", "/system/diagnostics", "/system/tokens",
]);
const r = (path: string, key: string, access?: NavRoute["access"]): NavRoute => ({
  path, labelKey: `nav.sub.${key}`, shellTitle: LEGACY.has(path), ...(access ? { access } : {}),
});

export const NAV_SECTIONS: NavSection[] = [
  { id: "map", labelKey: "nav.map", icon: MapIcon, routes: [r("/", "dashboard")] },
  { id: "devices", labelKey: "nav.devices", icon: Laptop, routes: [r("/peers", "peers"), r("/enrollment-keys", "enrollmentKeys")] },
  { id: "access", labelKey: "nav.access", icon: ShieldCheck, routes: [r("/access", "access"), r("/policies", "policies"), r("/ip-groups", "ipGroups"), r("/posture", "posture")] },
  { id: "networks", labelKey: "nav.networks", icon: Waypoints, routes: [r("/networks", "networks"), r("/routes", "routes"), r("/overlays", "overlays"), r("/gateways", "gateways"), r("/dns", "dns"), r("/sync", "sync")] },
  { id: "manage", labelKey: "nav.manage", icon: Users, routes: [r("/users", "users"), r("/groups", "groups"), r("/logs", "logs"), r("/integrations", "integrations", "system"), r("/downloads", "downloads", "system")] },
  { id: "settings", labelKey: "nav.settings", icon: Settings, routes: [
    r("/system", "system", "system"),
    r("/system/server", "systemServer", "system"),
    r("/system/backup", "systemBackup", "system"),
    r("/system/ad", "systemAd", "system"),
    r("/system/sso", "systemSso", "system"),
    r("/system/diagnostics", "systemDiagnostics", "system"),
    r("/system/organizations", "systemOrganizations", "superadmin"),
    r("/system/tokens", "systemTokens"),
  ] },
];

export function normalizePath(pathname: string): string {
  return pathname.replace(/\/+$/, "") || "/";
}

/** "/peers/12" belongs to "/peers" (the root route "/" only matches itself). */
function matches(routePath: string, clean: string): boolean {
  return routePath === clean || (routePath !== "/" && clean.startsWith(`${routePath}/`));
}

export function sectionForPath(pathname: string): NavSection {
  const clean = normalizePath(pathname);
  return (
    NAV_SECTIONS.find((s) => s.routes.some((rt) => rt.path === clean)) ??
    NAV_SECTIONS.find((s) => s.routes.some((rt) => matches(rt.path, clean))) ??
    NAV_SECTIONS[0]
  );
}

export function routeForPath(pathname: string): NavRoute | undefined {
  const clean = normalizePath(pathname);
  const routes = sectionForPath(clean).routes;
  return routes.find((rt) => rt.path === clean) ?? routes.find((rt) => matches(rt.path, clean));
}

export interface NavAccess {
  /** Global system pages (canSeeSystemPages). */
  system: boolean;
  /** Organizations page (isSuperadmin). */
  superadmin: boolean;
}

export const FULL_ACCESS: NavAccess = { system: true, superadmin: true };

export function routeVisible(route: NavRoute, access: NavAccess): boolean {
  if (route.access === "system") return access.system;
  if (route.access === "superadmin") return access.superadmin;
  return true;
}

/** Sections with only the routes this account may open (empty sections dropped). */
export function visibleSections(access: NavAccess): NavSection[] {
  return NAV_SECTIONS.map((s) => ({ ...s, routes: s.routes.filter((rt) => routeVisible(rt, access)) })).filter(
    (s) => s.routes.length > 0,
  );
}

/** The visible version of a section (same id), falling back to the section itself. */
export function visibleSection(section: NavSection, access: NavAccess): NavSection {
  return visibleSections(access).find((s) => s.id === section.id) ?? section;
}
