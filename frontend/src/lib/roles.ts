import type { Role } from "@/types/auth";

export const ROLES: readonly Role[] = ["admin", "operator", "viewer"];

/** Servers before roles existed send nothing: every dashboard account was a full admin. */
export function roleOf(user: { role?: string | null } | null | undefined): Role {
  const r = user?.role;
  return r === "operator" || r === "viewer" ? r : "admin";
}

/** Axios error → the server's `detail` string, if there is one. */
export function errorDetail(err: unknown): string | undefined {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof detail === "string" ? detail : undefined;
}

export const MFA_SETUP_EVENT = "netloom:mfa-setup-required";

type OrgAware = { role?: string | null; is_admin?: boolean; is_superadmin?: boolean | null } | null | undefined;

/** Superadmin: manages every organization. Only true when the server says so (multitenant servers). */
export function isSuperadmin(user: OrgAware): boolean {
  return user?.is_superadmin === true;
}

/**
 * Global system pages (server, backups, SSO, AD, diagnostics, status).
 * Servers before organizations don't send is_superadmin: everyone keeps seeing them as before.
 */
export function canSeeSystemPages(user: OrgAware): boolean {
  if (user?.is_superadmin === undefined || user?.is_superadmin === null) return true;
  return user.is_superadmin;
}

/** localStorage key holding the superadmin's active organization ("" / missing: all). */
export const ORG_STORAGE_KEY = "netloom.org";
export const ORG_HEADER = "X-Netloom-Org";

export function getActiveOrg(): number | null {
  try {
    const v = localStorage.getItem(ORG_STORAGE_KEY);
    const n = v ? Number(v) : NaN;
    return Number.isInteger(n) && n > 0 ? n : null;
  } catch {
    return null;
  }
}

export function setActiveOrg(id: number | null): void {
  try {
    if (id === null) localStorage.removeItem(ORG_STORAGE_KEY);
    else localStorage.setItem(ORG_STORAGE_KEY, String(id));
  } catch {
    /* storage blocked */
  }
}

/** What the navigation may show this account. */
export function navAccessOf(user: OrgAware): { system: boolean; superadmin: boolean } {
  return { system: canSeeSystemPages(user), superadmin: isSuperadmin(user) };
}
