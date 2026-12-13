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
