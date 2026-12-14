import client from "./client";

export interface Organization {
  id: number;
  name: string;
  slug: string;
  description: string | null;
  /** Comma separated: SSO accounts for verified emails of these domains land here. */
  email_domains?: string | null;
  created_at: string;
  updated_at: string;
  user_count: number;
  peer_count: number;
}

export interface OrganizationInput {
  name?: string;
  slug?: string;
  description?: string | null;
  email_domains?: string | null;
}

/** Superadmin only. The Default organization (id 1) cannot be deleted. */
export const organizationsApi = {
  list: () => client.get<Organization[]>("/organizations"),
  create: (data: OrganizationInput & { name: string }) => client.post<Organization>("/organizations", data),
  update: (id: number, data: OrganizationInput) => client.patch<Organization>(`/organizations/${id}`, data),
  remove: (id: number) => client.delete(`/organizations/${id}`),
};

export const DEFAULT_ORG_ID = 1;
