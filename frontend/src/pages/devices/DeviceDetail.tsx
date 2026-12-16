import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { MoveOrgButton } from "@/components/org/MoveOrgButton";
import { Activity, Download, LogOut, Pencil, Power, RefreshCw, ShieldCheck, ShieldX, Trash2, X } from "lucide-react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { peersApi } from "@/api/peers";
import { syncApi } from "@/api/sync";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { DeviceConnection } from "./DeviceConnection";
import { DeviceTraffic } from "./DeviceTraffic";
import { deviceState, formatAgo, type Presence } from "@/lib/deviceState";
import { cn } from "@/lib/utils";
import { CHANNEL_LABEL, STATE_LABEL, STATE_VARIANT, VENDOR_LABEL } from "@/pages/sync/labels";
import type { PeerGroup } from "@/types/network";
import type { Peer } from "@/types/peer";
import { CONFIG_PILL, PRESENCE_DOT, type RowAction } from "./DeviceTable";
import { DeviceIcon } from "./DeviceIcon";
import { awaitsApproval } from "./DeviceFilters";
import { Switch } from "@/components/ui/switch";
import { countryName } from "@/lib/countries";
import { parseServerDate } from "@/api/alerts";

interface Props {
  peer: Peer;
  groups: PeerGroup[];
  now: number;
  /** Every button funnels here: DevicesPage owns dialogs, mutations and confirms. */
  onAction: (peer: Peer, action: RowAction) => void;
  embedded?: boolean;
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

function Meta({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="rounded-m3-md bg-surface p-3">
      <dt className="text-[11px] font-bold text-muted-fg">{label}</dt>
      <dd className={cn("mt-1 truncate text-[13px] font-semibold text-on-surface", mono && "font-mono")}>{value}</dd>
    </div>
  );
}

function ActionButton({
  icon: Icon,
  label,
  onClick,
  danger,
  primary,
  disabled,
}: {
  icon: typeof Download;
  label: string;
  onClick: () => void;
  danger?: boolean;
  primary?: boolean;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className={cn(
        "disabled:cursor-not-allowed disabled:opacity-50",
        "flex min-h-11 items-center gap-2 rounded-full border px-4 text-sm font-semibold transition-colors focus-visible:ring-2 focus-visible:ring-primary focus-visible:outline-none",
        primary && "border-transparent bg-primary text-on-primary hover:opacity-90",
        danger && !primary && "border-danger/50 text-danger hover:bg-danger/10",
        !primary && !danger && "border-outline-variant text-on-surface hover:bg-surface-2",
      )}
    >
      <Icon className="size-4" aria-hidden />
      {label}
    </button>
  );
}

function Section({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="rounded-m3-md border border-outline-variant bg-surface p-3.5">
      <h3 className="text-sm font-bold text-on-surface">{title}</h3>
      {hint && <p className="mt-0.5 mb-3 text-xs text-muted-fg">{hint}</p>}
      <div className={cn(hint ? "" : "mt-2.5")}>{children}</div>
    </div>
  );
}

export function DeviceDetail({ peer, groups, now, onAction, embedded }: Props) {
  const { t } = useTranslation();
  const s = deviceState(peer, now);
  const groupName = new Map(groups.map((g) => [g.id, g.name]));
  const act = (action: RowAction) => onAction(peer, action);
  const isSite = peer.peer_type === "branch_office";

  // Sites may also be deployed over SSH (MikroTik / OPNsense): surface it here too.
  const syncOverview = useQuery({
    queryKey: ["sync-overview"],
    queryFn: () => syncApi.overview().then((r) => r.data),
    enabled: isSite,
  });
  const syncItem = syncOverview.data?.items.find((i) => i.peer_id === peer.id);

  const perms = useQuery({
    queryKey: ["peer-permissions", peer.id],
    queryFn: () => peersApi.getPermissions(peer.id).then((r) => r.data),
  });

  // Why each reachable network is reachable: the groups this device belongs to and the
  // per-network exceptions set on it (deny exceptions belong to the firewall, not here).
  const reasons: string[] = [];
  for (const id of peer.group_ids) {
    reasons.push(t("devices.detail.viaGroup", { name: groupName.get(id) ?? id }));
  }
  for (const o of perms.data?.overrides ?? []) {
    if (o.action === "allow") reasons.push(t("devices.detail.viaOverride", { name: o.network_name }));
  }

  const who = isSite ? t("devices.site") : (peer.owner ?? t("devices.noOwner"));
  const groupNames = peer.group_ids.map((id) => groupName.get(id)).filter(Boolean) as string[];

  return (
    <section
      aria-label={t("devices.detail.label", { name: peer.name })}
      className={cn(
        "flex flex-col gap-4",
        !embedded && "rounded-m3-xl border border-outline-variant bg-surface-1 p-5",
      )}
    >
      {/* ── Hero ─────────────────────────────────────────────────────────── */}
      <div className="flex items-start gap-3">
        <span className="relative flex size-12 shrink-0 items-center justify-center rounded-m3-lg bg-surface-2 text-on-surface-variant">
          <DeviceIcon peer={peer} className="size-6" />
          <span
            className={cn("absolute -right-0.5 -bottom-0.5 size-3 rounded-full ring-2 ring-surface-dim", PRESENCE_DOT[s.tunnel])}
            aria-hidden
          />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className={cn("truncate text-[22px] font-extrabold text-on-surface", !peer.is_enabled && "opacity-70")}>
              {peer.name}
            </h2>
            <span className="rounded-full bg-secondary-container px-2.5 py-0.5 text-[11px] font-bold text-on-secondary-container">
              {isSite ? t("devices.site") : t("devices.col.device")}
            </span>
            <span className="rounded-full border border-outline-variant px-2.5 py-0.5 text-[11px] font-bold text-on-surface-variant">
              {t(`devices.mode.${peer.tunnel_mode}`)}
            </span>
            {!peer.is_enabled && (
              <span className="rounded-full bg-warning/15 px-2.5 py-0.5 text-[11px] font-bold text-warning">
                {t("devices.suspended")}
              </span>
            )}
          </div>
          <p className="mt-1 text-[13px] text-on-surface-variant">
            {who}
            {peer.os ? ` · ${peer.os}` : ""} · <span className="font-mono">{peer.assigned_ip.split("/")[0]}</span>
          </p>
        </div>
      </div>

      {awaitsApproval(peer) && (
        <section
          aria-label={t("devices.approval.badge")}
          className="flex flex-col gap-3 rounded-m3-lg border border-warning/40 bg-warning/10 p-4"
        >
          <p className="text-sm text-on-surface">
            {peer.approval_status === "pending" ? t("devices.approval.newDevice") : t("devices.approval.newKey")}
          </p>
          {peer.pending_public_key && (
            <p className="font-mono text-xs text-on-surface-variant">
              {t("devices.approval.key")}: {peer.pending_public_key.slice(0, 12)}…
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            <ActionButton icon={ShieldCheck} label={t("devices.approval.approve")} onClick={() => act("approve")} primary />
            <ActionButton icon={ShieldX} label={t("devices.approval.reject")} onClick={() => act("reject")} danger />
          </div>
        </section>
      )}

      {peer.peer_type === "roadwarrior" && (peer.posture_status || peer.posture_exempt || peer.posture_quarantined
        || (peer.posture_checks ?? []).length > 0 || !!peer.posture_public_ip) && (
        <PostureBox peer={peer} now={now} />
      )}

      {peer.peer_type === "roadwarrior" && (peer.session_expiry_applies || peer.session_expiry_exempt) && (
        <SessionBox key={peer.id} peer={peer} now={now} />
      )}

      {/* ── Tabs ─────────────────────────────────────────────────────────── */}
      <Tabs defaultValue="summary">
        <TabsList className="w-full justify-start">
          <TabsTrigger value="summary">{t("devices.tabs.summary")}</TabsTrigger>
          <TabsTrigger value="config">{t("devices.tabs.config")}</TabsTrigger>
          <TabsTrigger value="device">{t("devices.tabs.device")}</TabsTrigger>
        </TabsList>

        {/* Resumen */}
        <TabsContent value="summary" className="space-y-4">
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
              <div className={cn("mt-1 inline-flex rounded-full px-2 py-0.5 text-xs font-bold", CONFIG_PILL[s.config])}>
                {t(`devices.config.${s.config}`)}
              </div>
              <div className="mt-0.5 font-mono text-[11px] text-muted-fg">
                {t("devices.detail.revision", { n: peer.config_revision })}
              </div>
            </div>
          </div>

          <dl className="grid grid-cols-2 gap-2 sm:grid-cols-3">
            <Meta label={t("devices.detail.meta.owner")} value={who} />
            <Meta label={t("devices.detail.meta.os")} value={peer.os ?? "—"} />
            {peer.client_version && <Meta label={t("devices.detail.meta.clientVersion")} value={peer.client_version} mono />}
            {peer.client_version && (
              <Meta label={t("devices.detail.meta.postQuantum")} value={peer.pq_protected ? t("devices.detail.meta.yes") : t("devices.detail.meta.no")} />
            )}
            <Meta label={t("devices.detail.meta.ip")} value={peer.assigned_ip.split("/")[0]} mono />
            <Meta label={t("devices.detail.meta.dns")} value={peer.dns ?? t("devices.detail.meta.noDns")} mono />
            {isSite && peer.remote_subnets.length > 0 && (
              <div className="col-span-2 rounded-m3-md bg-surface p-3 sm:col-span-3">
                <dt className="text-[11px] font-bold text-muted-fg">{t("devices.detail.meta.subnets")}</dt>
                <dd className="mt-1.5 flex flex-wrap gap-1.5">
                  {peer.remote_subnets.map((subnet) => (
                    <span key={subnet} className="rounded-full border border-outline-variant px-2.5 py-1 font-mono text-[11px] text-on-surface-variant">
                      {subnet}
                    </span>
                  ))}
                </dd>
              </div>
            )}
          </dl>

          <div>
            <h3 className="text-sm font-bold text-on-surface">{t("devices.detail.groupsTitle")}</h3>
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              {groupNames.length === 0 ? (
                <span className="text-xs text-muted-fg">{t("devices.detail.noGroups")}</span>
              ) : (
                groupNames.map((n) => (
                  <span key={n} className="rounded-full bg-secondary-container px-2.5 py-1 text-xs font-semibold text-on-secondary-container">
                    {n}
                  </span>
                ))
              )}
            </div>
          </div>

          <DeviceConnection peer={peer} />

          {!peer.is_system && <DeviceTraffic peer={peer} now={now} />}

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
        </TabsContent>

        {/* Configuración */}
        <TabsContent value="config" className="space-y-3">
          <Section title={t("devices.detail.configState")} hint={peer.sync_message || undefined}>
            <div className="flex flex-wrap items-center gap-3">
              <span className={cn("inline-flex rounded-full px-2.5 py-1 text-xs font-bold", CONFIG_PILL[s.config])}>
                {t(`devices.config.${s.config}`)}
              </span>
              <span className="font-mono text-xs text-on-surface-variant">
                {t("devices.detail.revision", { n: peer.config_revision })}
              </span>
              <span className="text-xs text-muted-fg">
                {t("devices.detail.lastDownload")}:{" "}
                <strong className="font-semibold text-on-surface-variant">
                  {peer.last_config_downloaded_at ? formatAgo(Math.max(0, Math.round((now - Date.parse(peer.last_config_downloaded_at)) / 1000)), t) : t("devices.detail.never")}
                </strong>
              </span>
              <span className="text-xs text-muted-fg">
                {t("devices.detail.lastApplied")}:{" "}
                <strong className="font-semibold text-on-surface-variant">
                  {peer.last_config_applied_at ? formatAgo(Math.max(0, Math.round((now - Date.parse(peer.last_config_applied_at)) / 1000)), t) : t("devices.detail.never")}
                </strong>
              </span>
            </div>
          </Section>

          <Section
            title={t("devices.detail.files")}
            hint={peer.key_source === "client" ? t("devices.detail.keyClientHint") : t("devices.detail.filesHint")}
          >
            <ActionButton
              icon={Download}
              label={t("devices.detail.download")}
              onClick={() => act("config")}
              disabled={peer.key_source === "client"}
            />
          </Section>

          <Section title={t("devices.detail.keyTitle")}>
            <p className="text-sm text-on-surface">
              {peer.key_source === "client" ? t("devices.detail.keyClient") : t("devices.detail.keyServer")}
            </p>
            {peer.key_rotated_at && (
              <p className="mt-1 text-xs text-on-surface-variant">
                {t("devices.detail.keyRotated", {
                  ago: formatAgo(Math.max(0, Math.round((now - Date.parse(peer.key_rotated_at)) / 1000)), t),
                })}
              </p>
            )}
          </Section>

          <Section title={t("devices.detail.applySection")} hint={t("devices.detail.applyHint")}>
            <ActionButton
              icon={RefreshCw}
              label={
                syncItem?.router
                  ? t("devices.actions.pendingRouter", { n: peer.config_revision })
                  : t("devices.actions.pendingClient", { n: peer.config_revision })
              }
              onClick={() => act(syncItem?.router ? "syncRouter" : "sync")}
              primary
            />
          </Section>

          {isSite && (
            <Section title={t("devices.detail.router")} hint={syncItem?.router ? t("devices.detail.routerHint") : undefined}>
              {syncItem?.router ? (
                <div className="flex flex-wrap items-center gap-2.5">
                  <Badge variant="outline">{VENDOR_LABEL[syncItem.router.vendor]}</Badge>
                  <span className="font-mono text-[13px] text-on-surface">
                    {syncItem.router.host}:{syncItem.router.port}
                  </span>
                  <Badge variant={STATE_VARIANT[syncItem.state]}>{STATE_LABEL[syncItem.state]}</Badge>
                  <span className="text-xs text-muted-fg">{CHANNEL_LABEL[syncItem.channel]}</span>
                </div>
              ) : (
                <p className="text-sm text-on-surface-variant">{t("devices.detail.routerMissing")}</p>
              )}
              <Link
                to="/sync"
                className="mt-3 inline-flex min-h-11 items-center gap-2 rounded-full border border-outline-variant px-4 text-sm font-semibold text-on-surface hover:bg-surface-2"
              >
                {t("devices.detail.routerOpen")}
              </Link>
            </Section>
          )}
        </TabsContent>

        {/* Equipo */}
        <TabsContent value="device" className="space-y-3">
          <Section title={t("devices.detail.editSection")} hint={t("devices.detail.editHint")}>
            <div className="flex flex-wrap gap-2">
              <ActionButton icon={Pencil} label={t("devices.detail.edit")} onClick={() => act("edit")} primary />
              <ActionButton icon={Activity} label={t("devices.actions.status")} onClick={() => act("status")} />
            </div>
          </Section>

          <Section title={t("devices.detail.groupsTitle")} hint={t("devices.detail.groupsHint")}>
            <div className="flex flex-wrap gap-1.5">
              {groupNames.length === 0 ? (
                <span className="text-xs text-muted-fg">{t("devices.detail.noGroups")}</span>
              ) : (
                groupNames.map((n) => (
                  <span key={n} className="rounded-full bg-secondary-container px-2.5 py-1 text-xs font-semibold text-on-secondary-container">
                    {n}
                  </span>
                ))
              )}
            </div>
          </Section>

          <Section title={t("devices.detail.maintenance")} hint={t("devices.detail.maintenanceHint")}>
            <div className="flex flex-wrap gap-2">
              <ActionButton
                icon={RefreshCw}
                label={t("devices.detail.regenerate")}
                onClick={() => act("regen")}
                disabled={peer.key_source === "client"}
              />
              <ActionButton
                icon={Power}
                label={peer.is_enabled ? t("devices.detail.disable") : t("devices.detail.enable")}
                onClick={() => act("toggle")}
              />
              <ActionButton icon={Trash2} label={t("devices.detail.delete")} onClick={() => act("delete")} danger />
              {!peer.is_system && <MoveOrgButton kind="peer" id={peer.id} name={peer.name} orgId={peer.org_id} />}
            </div>
          </Section>
        </TabsContent>
      </Tabs>
    </section>
  );
}


/** Where the device's traffic comes from: location and network posture checks use it. */
function PublicIpLine({ peer, now }: { peer: Peer; now: number }) {
  const { t, i18n } = useTranslation();
  const seenAt = peer.posture_public_ip_at ? parseServerDate(peer.posture_public_ip_at).getTime() : NaN;
  const ago = Number.isNaN(seenAt) ? null : formatAgo(Math.max(0, Math.floor((now - seenAt) / 1000)), t);
  const country = peer.posture_country
    ? `${countryName(peer.posture_country, i18n.language || "es")} (${peer.posture_country})`
    : t("postureChecks.device.countryUnknown");
  return (
    <p className="text-sm text-on-surface">
      <span className="font-semibold">{t("postureChecks.device.publicIp")}</span>{" "}
      <span className="font-mono">{peer.posture_public_ip}</span>
      {peer.posture_public_ip_source && (
        <span className="text-on-surface-variant"> · {t(`postureChecks.device.source.${peer.posture_public_ip_source}`)}</span>
      )}
      {" · "}{country}
      {ago && <span className="text-on-surface-variant"> · {t("postureChecks.device.seen", { ago })}</span>}
      {peer.posture_public_ip_stale && (
        <span className="block text-xs text-danger">{t("postureChecks.device.stale")}</span>
      )}
    </p>
  );
}

/** Device posture: what the device reported, what fails, and the exemption switch. */
function PostureBox({ peer, now }: { peer: Peer; now: number }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const exempt = useMutation({
    mutationFn: (value: boolean) => peersApi.setPostureExempt(peer.id, value),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["peers"] }),
  });
  const failures = peer.posture_failures ?? [];
  const status = peer.posture_exempt ? null : peer.posture_status;
  const tone = peer.posture_quarantined || status === "failing" ? "border-danger/40 bg-danger/10" : "border-outline-variant bg-surface-1";
  return (
    <section aria-label={t("devices.posture.title")} className={cn("flex flex-col gap-2 rounded-m3-lg border p-4", tone)}>
      <p className="text-sm font-semibold text-on-surface">
        {t("devices.posture.title")}
        {status && (
          <span className="ml-2 font-normal text-on-surface-variant">
            · {peer.posture_quarantined ? t("devices.posture.quarantined") : t(`devices.posture.${status}`)}
          </span>
        )}
      </p>
      {peer.posture_quarantined && <p className="text-sm text-on-surface">{t("devices.posture.quarantineDesc")}</p>}
      {peer.posture_public_ip && <PublicIpLine peer={peer} now={now} />}
      {!peer.posture_exempt && failures.length > 0 && (
        <ul className="list-disc pl-5 text-sm text-on-surface">
          {failures.map((f) => <li key={f.check}>{f.message}</li>)}
        </ul>
      )}
      {!peer.posture_exempt && (peer.posture_checks ?? []).length > 0 && (
        <div>
          <p className="text-xs font-semibold text-on-surface-variant">{t("postureChecks.device.title")}</p>
          <ul className="text-sm text-on-surface">
            {(peer.posture_checks ?? []).map((c) => (
              <li key={c.id}>
                <span className={c.status === "ok" ? "font-semibold" : "font-semibold text-danger"}>{c.name}</span>
                {" · "}{t(`postureChecks.device.${c.status}`)}
                {c.failures.length > 0 && (
                  <span className="text-on-surface-variant">: {c.failures.map((f) => f.message).join("; ")}</span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
      {(peer.posture_mdm ?? []).length > 0 && (
        <div>
          <p className="text-xs font-semibold text-on-surface-variant">{t("mdm.device.title")}</p>
          <ul className="text-sm text-on-surface">
            {(peer.posture_mdm ?? []).map((v) => (
              <li key={`${v.integration_id ?? "x"}-${v.integration}`}>
                {v.compliant
                  ? t("mdm.device.compliant", { name: v.integration })
                  : t("mdm.device.failing", { name: v.integration, detail: v.detail ?? "—" })}
                <span className="text-xs text-on-surface-variant">
                  {" · "}{t(v.matched_by === "serial" ? "mdm.device.bySerial" : "mdm.device.byHostname")}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
      <label className="flex min-h-11 cursor-pointer items-center gap-3 text-sm text-on-surface">
        <Switch
          checked={!!peer.posture_exempt}
          disabled={exempt.isPending}
          onCheckedChange={(v) => exempt.mutate(v)}
          aria-label={t("devices.posture.exempt")}
        />
        {t("devices.posture.exempt")}
      </label>
      <p className="text-xs text-on-surface-variant">{t("devices.posture.selfReport")}</p>
    </section>
  );
}

const DAY_MS = 86_400_000;

/** Session expiry: when the device needs a new sign-in, the exemption and "ask for a new sign-in". */
function SessionBox({ peer, now }: { peer: Peer; now: number }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [confirming, setConfirming] = useState(false);
  const done = () => qc.invalidateQueries({ queryKey: ["peers"] });
  const exempt = useMutation({
    mutationFn: (value: boolean) => peersApi.setSessionExpiryExempt(peer.id, value),
    onSuccess: done,
  });
  const requireLogin = useMutation({
    mutationFn: () => peersApi.requireLogin(peer.id),
    onSuccess: () => {
      setConfirming(false);
      return done();
    },
  });
  const left = peer.session_expires_at ? new Date(peer.session_expires_at).getTime() - now : null;
  // Past its end but not cut yet (the hub checks every minute or so): it is expired all the same.
  const expired = !!peer.session_expired || (!peer.session_expiry_exempt && left !== null && left <= 0);
  let state: string;
  if (peer.session_expiry_exempt) state = t("devices.session.exemptState");
  else if (expired || left === null) state = t("devices.session.expired");
  else {
    state = left < DAY_MS ? t("devices.session.today") : t("devices.session.left", { count: Math.ceil(left / DAY_MS) });
  }
  const tone = expired ? "border-danger/40 bg-danger/10" : "border-outline-variant bg-surface-1";
  return (
    <section aria-label={t("devices.session.title")} className={cn("flex flex-col gap-2 rounded-m3-lg border p-4", tone)}>
      <p className="text-sm font-semibold text-on-surface">
        {t("devices.session.title")}
        <span className="ml-2 font-normal text-on-surface-variant">· {state}</span>
      </p>
      {expired && <p className="text-sm text-on-surface">{t("devices.session.expiredDesc")}</p>}
      <label className="flex min-h-11 cursor-pointer items-center gap-3 text-sm text-on-surface">
        <Switch
          checked={!!peer.session_expiry_exempt}
          disabled={exempt.isPending}
          onCheckedChange={(v) => exempt.mutate(v)}
          aria-label={t("devices.session.exempt")}
        />
        {t("devices.session.exempt")}
      </label>
      {(exempt.isError || requireLogin.isError) && (
        <p role="alert" className="text-sm text-danger">{t("devices.session.error")}</p>
      )}
      {peer.session_expiry_applies && !expired && (
        confirming ? (
          <div className="flex flex-col gap-2 rounded-m3-md bg-warning/10 p-3">
            <p className="text-sm text-on-surface">{t("devices.session.confirm")}</p>
            <div className="flex flex-wrap gap-2">
              <ActionButton icon={LogOut} label={t("devices.session.confirmYes")} onClick={() => requireLogin.mutate()} danger />
              <ActionButton icon={X} label={t("devices.session.cancel")} onClick={() => setConfirming(false)} />
            </div>
          </div>
        ) : (
          <div>
            <ActionButton icon={LogOut} label={t("devices.session.require")} onClick={() => setConfirming(true)} />
          </div>
        )
      )}
    </section>
  );
}
