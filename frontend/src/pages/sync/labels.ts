import i18n from "i18next";
import type { SyncState } from "@/api/sync";

/** Getters so the labels follow the current language wherever they are read. */
export const STATE_LABEL: Record<SyncState, string> = {
  get in_sync() { return i18n.t("routers.state.inSync"); },
  get outdated() { return i18n.t("routers.state.outdated"); },
  get never() { return i18n.t("routers.state.never"); },
  get error() { return i18n.t("routers.state.error"); },
  get disabled() { return i18n.t("routers.state.disabled"); },
};

export const STATE_VARIANT: Record<SyncState, "success" | "warning" | "outline" | "destructive" | "secondary"> = {
  in_sync: "success",
  outdated: "warning",
  never: "outline",
  error: "destructive",
  disabled: "secondary",
};

export const CHANNEL_LABEL = {
  get router_ssh() { return i18n.t("routers.channel.routerSsh"); },
  get app() { return i18n.t("routers.channel.app"); },
  get manual() { return i18n.t("routers.channel.manual"); },
};

export const VENDOR_LABEL = { mikrotik: "MikroTik", opnsense: "OPNsense" } as const;
