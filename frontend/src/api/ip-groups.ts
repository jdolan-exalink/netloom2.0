import client from "./client";
import type { IpGroup, IpGroupDomain, IpGroupDomainInput, IpGroupEntry, IpGroupEntryInput } from "@/types/ip-group";

export const ipGroupsApi = {
  list: (networkId?: number) => {
    const params = networkId ? `?network_id=${networkId}` : "";
    return client.get<IpGroup[]>(`/ip-groups${params}`);
  },

  get: (id: number) => client.get<IpGroup>(`/ip-groups/${id}`),

  create: (data: {
    name: string;
    network_id: number;
    description?: string;
    entries?: IpGroupEntryInput[];
    domains?: IpGroupDomainInput[];
  }) =>
    client.post<IpGroup>("/ip-groups", data),

  update: (id: number, data: { name?: string; description?: string }) =>
    client.patch<IpGroup>(`/ip-groups/${id}`, data),

  delete: (id: number) => client.delete(`/ip-groups/${id}`),

  addEntry: (ipGroupId: number, entry: IpGroupEntryInput) =>
    client.post<IpGroupEntry>(`/ip-groups/${ipGroupId}/entries`, entry),

  updateEntry: (ipGroupId: number, entryId: number, entry: IpGroupEntryInput) =>
    client.patch<IpGroupEntry>(`/ip-groups/${ipGroupId}/entries/${entryId}`, entry),

  deleteEntry: (ipGroupId: number, entryId: number) =>
    client.delete(`/ip-groups/${ipGroupId}/entries/${entryId}`),

  addDomain: (ipGroupId: number, domain: IpGroupDomainInput) =>
    client.post<IpGroupDomain>(`/ip-groups/${ipGroupId}/domains`, domain),

  updateDomain: (ipGroupId: number, domainId: number, data: { trust_public_private?: boolean; label?: string | null }) =>
    client.patch<IpGroupDomain>(`/ip-groups/${ipGroupId}/domains/${domainId}`, data),

  deleteDomain: (ipGroupId: number, domainId: number) =>
    client.delete(`/ip-groups/${ipGroupId}/domains/${domainId}`),

  /** Queues the resource's exact domains for the hub's resolver (once every 30 s). */
  resolve: (ipGroupId: number) => client.post<{ queued: number }>(`/ip-groups/${ipGroupId}/resolve`),
};
