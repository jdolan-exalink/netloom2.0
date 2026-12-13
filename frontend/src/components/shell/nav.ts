import { Activity, Building2, Laptop, Network, Settings, ShieldCheck, Users, type LucideIcon } from "lucide-react";

export type NavSectionId = "map" | "devices" | "sites" | "people" | "access" | "activity" | "settings";

export interface NavRoute {
  path: string;
  labelKey: string;
  /** 1.x pages without their own header get a title + intro from the shell. */
  shellTitle?: boolean;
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
const r = (path: string, key: string): NavRoute => ({ path, labelKey: `nav.sub.${key}`, shellTitle: LEGACY.has(path) });

export const NAV_SECTIONS: NavSection[] = [
  { id: "map", labelKey: "nav.map", icon: Network, routes: [r("/", "dashboard")] },
  { id: "devices", labelKey: "nav.devices", icon: Laptop, routes: [r("/peers", "peers")] },
  { id: "sites", labelKey: "nav.sites", icon: Building2, routes: [r("/networks", "networks"), r("/overlays", "overlays"), r("/routes", "routes"), r("/gateways", "gateways"), r("/sync", "sync")] },
  { id: "people", labelKey: "nav.people", icon: Users, routes: [r("/users", "users"), r("/groups", "groups")] },
  { id: "access", labelKey: "nav.access", icon: ShieldCheck, routes: [r("/access", "access"), r("/policies", "policies"), r("/ip-groups", "ipGroups")] },
  { id: "activity", labelKey: "nav.activity", icon: Activity, routes: [r("/logs", "logs")] },
  { id: "settings", labelKey: "nav.settings", icon: Settings, routes: [
    r("/system", "system"),
    r("/system/server", "systemServer"),
    r("/system/backup", "systemBackup"),
    r("/system/ad", "systemAd"),
    r("/system/sso", "systemSso"),
    r("/system/diagnostics", "systemDiagnostics"),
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
