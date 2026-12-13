import client from "./client";
import type { MfaSetupResponse, OidcInfo, User } from "@/types/auth";

/** Full-page navigation target for "Sign in with …" (a redirect, never XHR). */
export const OIDC_START_URL = "/api/auth/oidc/start";

export const authApi = {
  login: (username: string, password: string, authMethod: string = "auto", otp?: string) =>
    client.post("/auth/login", { username, password, auth_method: authMethod, ...(otp ? { otp } : {}) }),

  logout: () => client.post("/auth/logout"),

  me: () => client.get<User>("/auth/me"),

  changePassword: (current_password: string, new_password: string) =>
    client.post("/auth/change-password", { current_password, new_password }),

  // ── Second factor (TOTP) ──
  mfaSetup: () => client.post<MfaSetupResponse>("/auth/mfa/setup"),
  mfaEnable: (code: string) => client.post<{ recovery_codes: string[] }>("/auth/mfa/enable", { code }),
  mfaDisable: (password: string, code: string) => client.post("/auth/mfa/disable", { password, code }),
  /** A full admin removes someone else's second factor (lost phone). */
  mfaReset: (userId: number) => client.post(`/auth/mfa/reset/${userId}`),

  // ── Single sign-on ──
  oidcInfo: () => client.get<OidcInfo>("/auth/oidc/info"),
};
