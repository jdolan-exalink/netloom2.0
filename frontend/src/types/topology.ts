export type ConfigState = "applied" | "pending" | "error";

export interface Topology {
  server: { endpoint: string; address: string; firewall_enabled: boolean };
  sites: { id: number; name: string; is_enabled: boolean; online: boolean; last_handshake: number; network_ids: number[] }[];
  networks: { id: number; name: string; subnet: string; site_id: number | null }[];
  devices: {
    id: number;
    name: string;
    owner: string | null;
    device_type: string | null;
    assigned_ip: string;
    is_enabled: boolean;
    online: boolean;
    last_handshake: number;
    config_state: ConfigState;
    group_ids: number[];
    reach: number[];
  }[];
  groups: { id: number; name: string; device_ids: number[]; reach: number[] }[];
  mesh?: { enabled: boolean; links: { a: number; b: number; state: "direct" | "relayed" }[] };
}
