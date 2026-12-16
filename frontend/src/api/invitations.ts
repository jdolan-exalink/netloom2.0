import client from "./client";

export type InviteRole = "admin" | "operator" | "viewer" | "user";
export type InviteLanguage = "es" | "en";
export type InvitationStatus = "pending" | "accepted" | "expired" | "revoked";

export interface Invitation {
  id: number;
  org_id: number;
  org_name?: string | null;
  email: string;
  role: InviteRole;
  groups: { id: number; name: string }[];
  language: InviteLanguage;
  status: InvitationStatus;
  created_at: string;
  expires_at: string;
  accepted_at: string | null;
  revoked_at: string | null;
  created_by_name: string | null;
  accepted_username: string | null;
  email_sent_at: string | null;
  email_error: string | null;
}

/** Right after creating or resending: the only time the link exists (the server keeps a hash). */
export interface IssuedInvitation extends Invitation {
  token: string;
  invite_url: string;
  email_status: "sent" | "failed" | "not_configured";
}

export interface InvitationCreate {
  email: string;
  role: InviteRole;
  group_ids: number[];
  expires_in_days: number;
  language: InviteLanguage;
  /** Superadmin only. */
  org_id?: number;
}

/** What the public invite page may show. */
export interface InvitationSummary {
  org_name: string;
  email: string;
  role: InviteRole;
  expires_at: string;
  suggested_username: string;
  sso_enabled: boolean;
  sso_label: string | null;
}

export const invitationsApi = {
  list: () => client.get<Invitation[]>("/v1/invitations"),
  create: (data: InvitationCreate) => client.post<IssuedInvitation>("/v1/invitations", data),
  resend: (id: number, data: { expires_in_days?: number; language?: InviteLanguage } = {}) =>
    client.post<IssuedInvitation>(`/v1/invitations/${id}/resend`, data),
  revoke: (id: number) => client.post<Invitation>(`/v1/invitations/${id}/revoke`),
};

export const publicInviteApi = {
  get: (token: string) => client.get<InvitationSummary>(`/auth/invitations/${encodeURIComponent(token)}`),
  accept: (token: string, data: { username: string; password: string; password_confirm: string }) =>
    client.post<{ username: string; dashboard: boolean }>(`/auth/invitations/${encodeURIComponent(token)}/accept`, data),
};

/** Full-page navigation: accept with SSO (a redirect, never XHR). */
export function inviteSsoUrl(token: string): string {
  return `/api/auth/oidc/start?invite=${encodeURIComponent(token)}`;
}
