import type { SyncState } from "@/api/sync";

export const STATE_LABEL: Record<SyncState, string> = {
  in_sync: "Al día",
  outdated: "Desactualizado",
  never: "Sin configurar",
  error: "Error",
  disabled: "Deshabilitado",
};

export const STATE_VARIANT: Record<SyncState, "success" | "warning" | "outline" | "destructive" | "secondary"> = {
  in_sync: "success",
  outdated: "warning",
  never: "outline",
  error: "destructive",
  disabled: "secondary",
};

export const CHANNEL_LABEL = { router_ssh: "Router por SSH", app: "App NetLoom", manual: "Manual" } as const;

export const VENDOR_LABEL = { mikrotik: "MikroTik", opnsense: "OPNsense" } as const;
