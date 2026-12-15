import client from "./client";

export interface GatewayNetwork { id: number; name: string; subnet: string }
export interface SiteGateway { peer_id: number; name: string; address: string; online: boolean; subnets: string[]; networks: GatewayNetwork[] }
export interface ExitCandidate { peer_id: number; name: string; peer_type: string; online: boolean }
export interface Gateways { sites: SiteGateway[]; exit_peer_id: number | null; exit_candidates: ExitCandidate[] }
export interface DnsSettings { enabled: boolean; domain: string; upstream: string | null; hub_ip: string }
export interface DnsForward { id: number; domain: string; servers: string[]; group_ids: number[]; enabled: boolean }
export interface DnsRecord { id: number | null; name: string; fqdn: string; address: string; source: "device" | "custom" | "hub" }

export const gatewaysApi = {
  get: () => client.get<Gateways>("/gateways"),
  setExit: (peer_id: number | null) => client.put<Gateways>("/gateways/exit", { peer_id }),
  dns: () => client.get<DnsSettings>("/dns"),
  updateDns: (body: Partial<Omit<DnsSettings, "hub_ip">>) => client.put<DnsSettings>("/dns", body),
  records: () => client.get<DnsRecord[]>("/dns/records"),
  addRecord: (name: string, address: string) => client.post<DnsRecord>("/dns/records", { name, address }),
  deleteRecord: (id: number) => client.delete(`/dns/records/${id}`),
  forwards: () => client.get<DnsForward[]>("/dns/forwards"),
  addForward: (body: { domain: string; servers: string[]; group_ids: number[] }) =>
    client.post<DnsForward>("/dns/forwards", body),
  updateForward: (id: number, body: Partial<Pick<DnsForward, "servers" | "group_ids" | "enabled">>) =>
    client.patch<DnsForward>(`/dns/forwards/${id}`, body),
  deleteForward: (id: number) => client.delete(`/dns/forwards/${id}`),
};
