import { Laptop, Router, Server, Smartphone, type LucideIcon } from "lucide-react";
import type { Peer } from "@/types/peer";

const ICONS: Record<string, LucideIcon> = {
  laptop: Laptop,
  ios: Smartphone,
  android: Smartphone,
  router: Router,
  server: Server,
};

export function DeviceIcon({ peer, className }: { peer: Peer; className?: string }) {
  const Icon = ICONS[peer.device_type ?? ""] ?? (peer.peer_type === "branch_office" ? Router : Laptop);
  return <Icon className={className} aria-hidden />;
}
