import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Download, KeyRound, Pencil, Power, QrCode, RefreshCw, Router, Trash2, Users } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { peersApi } from "@/api/peers";
import { deviceState, formatAgo, type Presence } from "@/lib/deviceState";
import { cn } from "@/lib/utils";
import type { PeerGroup } from "@/types/network";
import type { Peer } from "@/types/peer";
import { ConfirmDialog } from "./ConfirmDialog";
import { CONFIG_PILL } from "./DeviceTable";
import { downloadPeerConfigFile } from "./legacyDialogs";

export type DeviceDialog = "qr" | "edit" | "groups" | "sync" | null;

interface Props {
  peer: Peer;
  groups: PeerGroup[];
  now: number;
  onClose?: () => void;
  onOpenDialog: (d: Exclude<DeviceDialog, null>) => void;
  onRemoved: () => void;
}

const PRESENCE_TEXT: Record<Presence, string> = {
  yes: "text-success",
  no: "text-on-surface-variant",
  never: "text-on-surface-variant",
  na: "text-on-surface-variant",
};

function Tile({ label, value, sub, tone }: { label: string; value: string; sub?: string; tone: string }) {
  return (
    <div className="rounded-m3-md bg-surface p-3">
      <div className="text-[11px] font-bold text-muted-fg">{label}</div>
      <div className={cn("mt-1 text-sm font-extrabold", tone)}>{value}</div>
      {sub && <div className="mt-0.5 text-[11px] text-muted-fg">{sub}</div>}
    </div>
  );
}

function ActionButton({ icon: Icon, label, onClick, danger }: { icon: typeof Download; label: string; onClick: () => void; danger?: boolean }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        "flex min-h-11 items-center gap-2 rounded-full border px-4 text-sm font-semibold",
        danger ? "border-danger/50 text-danger hover:bg-danger/10" : "border-outline-variant text-on-surface hover:bg-surface-2",
      )}
    >
      <Icon className="size-4" aria-hidden />
      {label}
    </button>
  );
}

export function DeviceDetail({ peer, groups, now, onClose, onOpenDialog, onRemoved }: Props) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [confirm, setConfirm] = useState<"delete" | "regen" | null>(null);
  const s = deviceState(peer, now);
  const groupName = new Map(groups.map((g) => [g.id, g.name]));

  const perms = useQuery({
    queryKey: ["peer-permissions", peer.id],
    queryFn: () => peersApi.getPermissions(peer.id).then((r) => r.data),
  });

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["peers"] });
    qc.invalidateQueries({ queryKey: ["topology"] });
  };
      qc.invalidateQueries({ queryKey: ["topology"] });
  const revoke = useMutation({
    mutationFn: () => peersApi.revoke(peer.id),
    onSuccess: () => {
      setConfirm(null);
      refresh();
      onRemoved();
    },
  });
  const regen = useMutation({
    mutationFn: () => peersApi.regenerateKeys(peer.id),
    onSuccess: () => {
      setConfirm(null);
      refresh();
    },
  });
  const toggle = useMutation({ mutationFn: () => peersApi.toggle(peer.id), onSuccess: refresh });

  // One row per reachable CIDR, labelled with where the permission comes from.
  const sources = new Map<string, string>();
  for (const g of perms.data?.group_policies ?? []) {
    if (g.action === "allow") sources.set(g.zone_name, t("devices.detail.viaGroup", { name: groupName.get(g.group_id) ?? g.group_id }));
  }
  for (const o of perms.data?.overrides ?? []) {
    if (o.action === "allow") sources.set(o.zone_name, t("devices.detail.viaOverride"));
  }
  const reasons = [...sources.values()];

  const isSite = peer.peer_type === "branch_office";
  const who = isSite ? t("devices.site") : (peer.owner ?? t("devices.noOwner"));

  return (
    <section
      aria-label={t("devices.detail.label", { name: peer.name })}
      className="flex flex-col gap-4 rounded-m3-xl border border-outline-variant bg-surface-1 p-5"
    >
      {onClose && (
        <button type="button" onClick={onClose} className="flex min-h-11 items-center gap-2 self-start text-sm font-semibold text-primary">
          <ArrowLeft className="size-4" aria-hidden />
          {t("devices.detail.close")}
        </button>
      )}
      <div>
        <div className="text-[10px] font-bold uppercase tracking-[0.14em] text-muted-fg">
          {isSite ? t("devices.site") : t("devices.col.device")}
          {peer.os ? ` · ${peer.os}` : ""}
        </div>
        <h2 className="mt-1.5 flex items-center gap-2 text-[22px] font-extrabold text-on-surface">
          {isSite && <Router className="size-5 text-muted-fg" aria-hidden />}
          {peer.name}
        </h2>
        <p className="mt-1 text-[13px] text-on-surface-variant">
          {who} · <span className="font-mono">{peer.assigned_ip.split("/")[0]}</span>
        </p>
      </div>

      <div className="grid grid-cols-3 gap-2">
        <Tile
          label={t("devices.detail.connected")}
          value={t(`devices.presence.${s.connected}`)}
          sub={s.connected === "na" ? undefined : formatAgo(s.lastSeenAgoS, t)}
          tone={PRESENCE_TEXT[s.connected]}
        />
        <Tile
          label={t("devices.detail.tunnel")}
          value={t(`devices.tunnelState.${s.tunnel}`)}
          sub={s.tunnel === "never" ? undefined : formatAgo(s.handshakeAgoS, t)}
          tone={PRESENCE_TEXT[s.tunnel]}
        />
        <div className="rounded-m3-md bg-surface p-3">
          <div className="text-[11px] font-bold text-muted-fg">{t("devices.detail.config")}</div>
          <div className={cn("mt-1 inline-flex rounded-full px-2 py-0.5 text-xs font-bold", CONFIG_PILL[s.config])}>{t(`devices.config.${s.config}`)}</div>
          <div className="mt-0.5 font-mono text-[11px] text-muted-fg">{t("devices.detail.revision", { n: peer.config_revision })}</div>
        </div>
      </div>

      <div>
        <h3 className="text-sm font-bold text-on-surface">{t("devices.detail.reach")}</h3>
        <p className="mt-0.5 mb-2 text-xs text-muted-fg">{t("devices.detail.reachHint")}</p>
        {perms.isLoading ? (
          <p className="text-sm text-muted-fg">{t("devices.detail.loading")}</p>
        ) : (perms.data?.final_cidrs ?? []).length === 0 ? (
          <p className="rounded-m3-md bg-surface-2 p-3 text-sm text-on-surface-variant">{t("devices.detail.reachNone")}</p>
        ) : (
          <ul className="flex flex-col gap-1.5">
            {(perms.data?.final_cidrs ?? []).map((cidr) => (
              <li key={cidr} className="flex items-center justify-between gap-2 rounded-m3-md bg-surface-2 px-3 py-2.5 text-[13px]">
                <span className="font-mono font-semibold text-on-surface">{cidr}</span>
                <span className="text-xs text-on-surface-variant">{reasons.join(" · ")}</span>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="flex flex-wrap gap-2 border-t border-outline-variant pt-4">
        <ActionButton icon={Download} label={t("devices.detail.download")} onClick={() => void downloadPeerConfigFile(peer, "standard")} />
        {!isSite && <ActionButton icon={QrCode} label={t("devices.detail.qr")} onClick={() => onOpenDialog("qr")} />}
        {isSite && <ActionButton icon={Router} label={t("devices.detail.mikrotik")} onClick={() => void downloadPeerConfigFile(peer, "mikrotik")} />}
        {s.config !== "applied" && <ActionButton icon={RefreshCw} label={t("devices.detail.apply")} onClick={() => onOpenDialog("sync")} />}
        <ActionButton icon={Pencil} label={t("devices.detail.edit")} onClick={() => onOpenDialog("edit")} />
        <ActionButton icon={Users} label={t("devices.detail.groups")} onClick={() => onOpenDialog("groups")} />
        <ActionButton icon={KeyRound} label={t("devices.detail.regenerate")} onClick={() => setConfirm("regen")} />
        <ActionButton icon={Power} label={peer.is_enabled ? t("devices.detail.disable") : t("devices.detail.enable")} onClick={() => toggle.mutate()} />
        <ActionButton icon={Trash2} label={t("devices.detail.delete")} onClick={() => setConfirm("delete")} danger />
      </div>

      <ConfirmDialog
        open={confirm === "delete"}
        danger
        busy={revoke.isPending}
        title={t("devices.confirm.deleteTitle", { name: peer.name })}
        body={t("devices.confirm.deleteBody")}
        action={t("devices.confirm.deleteAction")}
        onConfirm={() => revoke.mutate()}
        onCancel={() => setConfirm(null)}
      />
      <ConfirmDialog
        open={confirm === "regen"}
        busy={regen.isPending}
        title={t("devices.confirm.regenTitle", { name: peer.name })}
        body={t("devices.confirm.regenBody")}
        action={t("devices.confirm.regenAction")}
        onConfirm={() => regen.mutate()}
        onCancel={() => setConfirm(null)}
      />
    </section>
  );
}
