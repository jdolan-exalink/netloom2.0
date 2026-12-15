import client from "./client";

export interface ScimToken {
  id: number;
  name: string;
  org_id: number;
  org_name: string | null;
  prefix: string;
  created_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
}

export interface ScimGroup {
  id: string;
  org_id: number;
  display_name: string;
  peer_group_id: number | null;
  members: number;
  org_name: string | null;
  options: { id: number; name: string }[];  // NetLoom groups of its organization
}

export const scimApi = {
  listTokens: () => client.get<ScimToken[]>("/system/scim/tokens"),
  createToken: (data: { name: string; org_id: number }) =>
    client.post<ScimToken & { token: string }>("/system/scim/tokens", data),
  revokeToken: (id: number) => client.delete(`/system/scim/tokens/${id}`),
  listGroups: () => client.get<ScimGroup[]>("/system/scim/groups"),
  linkGroup: (id: string, peerGroupId: number | null) =>
    client.patch(`/system/scim/groups/${id}`, { peer_group_id: peerGroupId }),
};
