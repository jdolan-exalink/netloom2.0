import client from "./client";

/** An extra VPN network: its own WireGuard interface (wg1, wg2, ...), subnet, key and UDP port. */
export interface Overlay {
  id: number;
  name: string;
  interface_name: string;
  subnet: string;
  address: string;
  listen_port: number;
  public_key: string;
  mtu: number | null;
  dns: string | null;
  endpoint: string | null;
  effective_endpoint: string;
  enabled: boolean;
  isolated: boolean;
  description: string | null;
  peer_count: number;
  is_up: boolean | null;
  created_at: string | null;
  updated_at: string | null;
}

/** The implicit default network served by the server settings (wg0). */
export interface DefaultOverlay {
  name: string;
  interface_name: string;
  subnet: string;
  address: string;
  listen_port: number;
  endpoint: string;
  peer_count: number;
}

export interface OverlayList {
  default: DefaultOverlay | null;
  overlays: Overlay[];
  suggested_interface: string;
  suggested_port: number;
}

export interface OverlayCreate {
  name: string;
  subnet: string;
  interface_name?: string | null;
  listen_port?: number | null;
  mtu?: number | null;
  dns?: string | null;
  endpoint?: string | null;
  enabled?: boolean;
  isolated?: boolean;
  description?: string | null;
}

export type OverlayUpdate = Partial<Omit<OverlayCreate, "subnet" | "interface_name">>;

export const overlaysApi = {
  list: () => client.get<OverlayList>("/overlays"),
  create: (body: OverlayCreate) => client.post<Overlay>("/overlays", body),
  update: (id: number, body: OverlayUpdate) => client.patch<Overlay>(`/overlays/${id}`, body),
  enable: (id: number) => client.post<Overlay>(`/overlays/${id}/enable`),
  disable: (id: number) => client.post<Overlay>(`/overlays/${id}/disable`),
  remove: (id: number) => client.delete(`/overlays/${id}`),
};
