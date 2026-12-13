export type Role = "admin" | "operator" | "viewer";

export interface User {
  id: number;
  username: string;
  email?: string | null;
  must_change_password: boolean;
  onboarding_completed: boolean;
  is_admin: boolean;
  /** Dashboard role; older servers don't send it (treated as admin). */
  role?: Role;
  totp_enabled?: boolean;
  /** The server requires MFA and this account has none yet: set it up before anything else. */
  mfa_setup_required?: boolean;
  /** Organization of the account (multitenant servers). */
  org_id?: number;
  org_name?: string;
  /** Manages every organization and the global system settings. */
  is_superadmin?: boolean;
}

export interface MfaSetupResponse {
  secret: string;
  uri: string;
  qr_svg: string;
}

export interface OidcInfo {
  enabled: boolean;
  label: string | null;
}
