import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { isAxiosError } from "axios";
import { Plus, ShieldAlert, ShieldCheck, Trash2 } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { groupsApi, networksApi } from "@/api/networks";
import { peersApi } from "@/api/peers";
import { useAuth } from "@/contexts/AuthContext";
import { cn } from "@/lib/utils";
import type { DeviceType, Peer, TunnelMode } from "@/types/peer";
import type { Network } from "@/types/network";

type OverrideAction = "allow" | "deny";

interface Override {
  network_id: number;
  network_name: string;
  subnet: string;
  action: OverrideAction;
  reason?: string;
}

function Section({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <section className="rounded-m3-lg border border-outline-variant bg-surface p-3.5">
      <h3 className="text-sm font-bold text-on-surface">{title}</h3>
      {hint && <p className="mt-0.5 mb-3 text-xs text-muted-fg">{hint}</p>}
      <div className={cn("flex flex-col gap-3", hint ? "" : "mt-2.5")}>{children}</div>
    </section>
  );
}

function Field({
  label,
  hint,
  htmlFor,
  children,
}: {
  label: string;
  hint?: string;
  htmlFor?: string;
  children: React.ReactNode;
}) {
  return (
    <div>
      <Label htmlFor={htmlFor} className="text-xs font-semibold">
        {label}
      </Label>
      <div className="mt-1">{children}</div>
      {hint && <p className="mt-1 text-xs text-muted-fg">{hint}</p>}
    </div>
  );
}

const ROADWARRIOR_TYPES: DeviceType[] = ["laptop", "ios", "android", "server", "user"];
const SITE_TYPES: DeviceType[] = ["router", "server"];

/**
 * The whole device in one screen: identity, network, local account, groups and the
 * per-network access exceptions. Everything here reaches the config on save.
 */
export function EditPeerDialog({
  peer,
  open,
  onOpenChange,
}: {
  peer: Peer | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { t } = useTranslation();
  const { user } = useAuth();
  const qc = useQueryClient();
  const isSite = peer?.peer_type === "branch_office";
  const canEditAccount = !!user?.is_admin && !isSite;

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [deviceType, setDeviceType] = useState<DeviceType>("laptop");
  const [networkId, setNetworkId] = useState<number | "">("");
  const [dns, setDns] = useState("");
  const [tunnelMode, setTunnelMode] = useState<TunnelMode>("split");
  const [keepalive, setKeepalive] = useState("25");
  const [subnets, setSubnets] = useState<string[]>([]);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [groupIds, setGroupIds] = useState<number[]>([]);
  const [overrides, setOverrides] = useState<Override[]>([]);
  const [addNetwork, setAddNetwork] = useState<number | "">("");
  const [addAction, setAddAction] = useState<OverrideAction>("allow");
  const [addReason, setAddReason] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  const { data: groups = [] } = useQuery({
    queryKey: ["groups"],
    queryFn: () => groupsApi.list().then((r) => r.data),
    enabled: open,
  });
  const { data: networks = [] } = useQuery({
    queryKey: ["networks"],
    queryFn: () => networksApi.list().then((r) => r.data),
    enabled: open,
  });
  const perms = useQuery({
    queryKey: ["peer-permissions", peer?.id],
    queryFn: () => peersApi.getPermissions(peer!.id).then((r) => r.data),
    enabled: open && !!peer,
  });

  // Re-seed every time the dialog opens on a device. Keyed on the id, not the object:
  // the peers query refetches every 15s and would wipe what is being typed.
  useEffect(() => {
    if (!peer || !open) return;
    setName(peer.name);
    setDescription(peer.description ?? "");
    setDeviceType(peer.device_type ?? (peer.peer_type === "branch_office" ? "router" : "laptop"));
    setNetworkId(peer.network_id ?? "");
    setDns(peer.dns ?? "");
    setTunnelMode(peer.tunnel_mode);
    setKeepalive(String(peer.persistent_keepalive));
    setSubnets(peer.remote_subnets);
    setUsername(peer.owner ?? "");
    setPassword("");
    setGroupIds(peer.group_ids);
    setError("");
    setNotice("");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [peer?.id, open]);

  useEffect(() => {
    if (perms.data) setOverrides(perms.data.overrides);
  }, [perms.data]);

  const lanNetworks = networks.filter((n: Network) => n.network_type === "lan");
  const overriddenIds = new Set(overrides.map((o) => o.network_id));
  const addableNetworks = lanNetworks.filter((n) => !overriddenIds.has(n.id));

  const save = async () => {
    if (!peer) return;
    setError("");
    setNotice("");
    if (!name.trim()) {
      setError(t("devices.edit.nameRequired"));
      return;
    }
    setBusy(true);
    try {
      const payload: Parameters<typeof peersApi.update>[1] = {
        name: name.trim(),
        description: description.trim() || null,
        device_type: deviceType,
        network_id: networkId === "" ? null : Number(networkId),
        dns: dns.trim() || null,
        persistent_keepalive: Number(keepalive) || 25,
        ...(isSite ? { remote_subnets: subnets.filter(Boolean) } : { tunnel_mode: tunnelMode }),
        ...(canEditAccount && username.trim()
          ? { username: username.trim(), ...(password ? { password } : {}) }
          : {}),
      };
      await peersApi.update(peer.id, payload);

      const before = perms.data?.overrides ?? [];
      const beforeIds = new Set(before.map((o) => o.network_id));
      const currentIds = new Set(overrides.map((o) => o.network_id));

      const sorted = (ids: number[]) => ids.slice().sort((a, b) => a - b).join();
      if (sorted(groupIds) !== sorted(peer.group_ids)) await peersApi.updateGroups(peer.id, groupIds);

      // Exceptions are stored one by one: the new ones first, then the ones taken away.
      for (const o of overrides) {
        if (!beforeIds.has(o.network_id)) {
          await peersApi.upsertOverride(peer.id, o.network_id, o.action, o.reason);
        }
      }
      for (const o of before) {
        if (!currentIds.has(o.network_id)) await peersApi.deleteOverride(peer.id, o.network_id);
      }

      qc.invalidateQueries({ queryKey: ["peers"] });
      qc.invalidateQueries({ queryKey: ["topology"] });
      qc.invalidateQueries({ queryKey: ["peer-permissions"] });
      qc.invalidateQueries({ queryKey: ["groups"] });
      onOpenChange(false);
    } catch (err) {
      // A 503 with saved=true means the change is stored but the firewall could not be
      // applied yet: show it as a pending notice, not as a failed save.
      if (isAxiosError(err) && err.response?.data?.saved) {
        setNotice(String(err.response.data.detail ?? ""));
      } else if (isAxiosError(err)) {
        setError(String(err.response?.data?.detail ?? err.message));
      } else {
        setError(String(err));
      }
    } finally {
      setBusy(false);
    }
  };

  if (!peer) return null;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{t("devices.edit.title", { name: peer.name })}</DialogTitle>
          <DialogDescription>{t("devices.edit.description")}</DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-3">
          <Section title={t("devices.edit.sectionData")}>
            <Field label={t("devices.edit.name")} htmlFor="edit-peer-name">
              <Input
                id="edit-peer-name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                autoFocus
              />
            </Field>
            <Field label={t("devices.edit.descriptionField")} htmlFor="edit-peer-description">
              <Input
                id="edit-peer-description"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder={t("devices.edit.descriptionPlaceholder")}
              />
            </Field>
            <Field label={t("devices.edit.deviceType")} htmlFor="edit-peer-type">
              <select
                id="edit-peer-type"
                value={deviceType}
                onChange={(e) => setDeviceType(e.target.value as DeviceType)}
                className="flex h-11 w-full rounded-m3-md border border-outline-variant bg-surface-dim px-3 text-sm text-on-surface"
              >
                {(isSite ? SITE_TYPES : ROADWARRIOR_TYPES).map((dt) => (
                  <option key={dt} value={dt}>
                    {t(`devices.edit.types.${dt}`)}
                  </option>
                ))}
              </select>
            </Field>
          </Section>

          <Section title={t("devices.edit.sectionNetwork")}>
            <Field label={t("devices.edit.lan")} hint={t("devices.edit.lanHint")} htmlFor="edit-peer-lan">
              <select
                id="edit-peer-lan"
                value={networkId}
                onChange={(e) => setNetworkId(e.target.value === "" ? "" : Number(e.target.value))}
                className="flex h-11 w-full rounded-m3-md border border-outline-variant bg-surface-dim px-3 text-sm text-on-surface"
              >
                <option value="">{t("devices.edit.noLan")}</option>
                {lanNetworks.map((n) => (
                  <option key={n.id} value={n.id}>
                    {n.name} ({n.subnet})
                  </option>
                ))}
              </select>
            </Field>

            {isSite && (
              <div>
                <Label className="text-xs font-semibold">{t("devices.edit.subnets")}</Label>
                <p className="mt-0.5 mb-2 text-xs text-muted-fg">{t("devices.edit.subnetsHint")}</p>
                <div className="flex flex-col gap-2">
                  {subnets.map((cidr, i) => (
                    <div key={i} className="flex gap-2">
                      <Input
                        value={cidr}
                        aria-label={`${t("devices.edit.subnet")} ${i + 1}`}
                        placeholder="192.168.50.0/24"
                        onChange={(e) =>
                          setSubnets((cur) => cur.map((c, idx) => (idx === i ? e.target.value : c)))
                        }
                      />
                      <button
                        type="button"
                        aria-label={`${t("devices.edit.removeSubnet")} ${i + 1}`}
                        onClick={() => setSubnets((cur) => cur.filter((_, idx) => idx !== i))}
                        className="flex size-11 shrink-0 items-center justify-center rounded-m3-md text-on-surface-variant hover:bg-surface-2 hover:text-danger"
                      >
                        <Trash2 className="size-4" aria-hidden />
                      </button>
                    </div>
                  ))}
                  <button
                    type="button"
                    onClick={() => setSubnets((cur) => [...cur, ""])}
                    className="flex min-h-11 items-center justify-center gap-2 rounded-m3-md border border-dashed border-outline-variant text-sm font-semibold text-on-surface-variant hover:bg-surface-2"
                  >
                    <Plus className="size-4" aria-hidden />
                    {t("devices.edit.addSubnet")}
                  </button>
                </div>
              </div>
            )}

            <div className="grid gap-3 sm:grid-cols-2">
              <Field label={t("devices.edit.dns")} hint={t("devices.edit.dnsHint")} htmlFor="edit-peer-dns">
                <Input
                  id="edit-peer-dns"
                  value={dns}
                  placeholder="10.10.10.10"
                  onChange={(e) => setDns(e.target.value)}
                />
              </Field>
              {!isSite && (
                <Field label={t("devices.edit.tunnelMode")} htmlFor="edit-peer-mode">
                  <select
                    id="edit-peer-mode"
                    value={tunnelMode}
                    onChange={(e) => setTunnelMode(e.target.value as TunnelMode)}
                    className="flex h-11 w-full rounded-m3-md border border-outline-variant bg-surface-dim px-3 text-sm text-on-surface"
                  >
                    <option value="split">{t("devices.mode.split")}</option>
                    <option value="full">{t("devices.mode.full")}</option>
                  </select>
                </Field>
              )}
              {!isSite && (
                <Field label={t("devices.edit.keepalive")} htmlFor="edit-peer-keepalive">
                  <Input
                    id="edit-peer-keepalive"
                    type="number"
                    min={0}
                    value={keepalive}
                    onChange={(e) => setKeepalive(e.target.value)}
                  />
                </Field>
              )}
            </div>
          </Section>

          {canEditAccount && (
            <Section title={t("devices.edit.sectionAccount")} hint={t("devices.edit.accountHint")}>
              <div className="grid gap-3 sm:grid-cols-2">
                <Field label={t("devices.edit.username")} htmlFor="edit-peer-username">
                  <Input
                    id="edit-peer-username"
                    value={username}
                    autoComplete="off"
                    placeholder={peer.owner ?? "juan"}
                    onChange={(e) => setUsername(e.target.value)}
                  />
                </Field>
                <Field
                  label={t("devices.edit.password")}
                  hint={t("devices.edit.passwordHint")}
                  htmlFor="edit-peer-password"
                >
                  <Input
                    id="edit-peer-password"
                    type="password"
                    autoComplete="new-password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                  />
                </Field>
              </div>
            </Section>
          )}

          <Section title={t("devices.edit.sectionGroups")} hint={t("devices.edit.groupsHint")}>
            {groups.length === 0 ? (
              <p className="text-sm text-on-surface-variant">{t("devices.edit.noGroups")}</p>
            ) : (
              <div className="flex flex-col gap-1">
                {groups.map((g) => {
                  const checked = groupIds.includes(g.id);
                  return (
                    <label
                      key={g.id}
                      className="flex min-h-11 cursor-pointer items-center gap-3 rounded-m3-md px-2 hover:bg-surface-2"
                    >
                      <input
                        type="checkbox"
                        className="size-4 accent-(--md-primary)"
                        checked={checked}
                        onChange={() =>
                          setGroupIds((cur) =>
                            checked ? cur.filter((id) => id !== g.id) : [...cur, g.id],
                          )
                        }
                      />
                      <span className="min-w-0">
                        <span className="block text-sm font-semibold text-on-surface">{g.name}</span>
                        {g.description && (
                          <span className="block truncate text-xs text-muted-fg">{g.description}</span>
                        )}
                      </span>
                    </label>
                  );
                })}
              </div>
            )}
          </Section>

          <Section title={t("devices.edit.sectionAccess")} hint={t("devices.edit.accessHint")}>
            {overrides.length === 0 ? (
              <p className="text-sm text-on-surface-variant">{t("devices.edit.noOverrides")}</p>
            ) : (
              <ul className="flex flex-col gap-1.5">
                {overrides.map((o) => (
                  <li
                    key={o.network_id}
                    className="flex items-center gap-3 rounded-m3-md bg-surface-2 px-3 py-2.5"
                  >
                    <span
                      className={cn(
                        "inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-bold",
                        o.action === "allow" ? "bg-success/15 text-success" : "bg-danger/15 text-danger",
                      )}
                    >
                      {o.action === "allow" ? (
                        <ShieldCheck className="size-3" aria-hidden />
                      ) : (
                        <ShieldAlert className="size-3" aria-hidden />
                      )}
                      {t(o.action === "allow" ? "devices.edit.allow" : "devices.edit.deny")}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-sm font-semibold text-on-surface">
                        {o.network_name}
                      </span>
                      <span className="block truncate font-mono text-[11px] text-muted-fg">{o.subnet}</span>
                    </span>
                    <button
                      type="button"
                      aria-label={`${t("devices.edit.removeAccess")} ${o.network_name}`}
                      onClick={() =>
                        setOverrides((cur) => cur.filter((x) => x.network_id !== o.network_id))
                      }
                      className="flex size-9 shrink-0 items-center justify-center rounded-full text-on-surface-variant hover:bg-surface hover:text-danger"
                    >
                      <Trash2 className="size-4" aria-hidden />
                    </button>
                  </li>
                ))}
              </ul>
            )}

            {addableNetworks.length > 0 && (
              <div className="flex flex-col gap-2 rounded-m3-md border border-dashed border-outline-variant p-2.5">
                <div className="flex flex-wrap gap-2">
                  <select
                    value={addNetwork}
                    aria-label={t("devices.edit.pickNetwork")}
                    onChange={(e) => setAddNetwork(e.target.value === "" ? "" : Number(e.target.value))}
                    className="h-11 min-w-0 flex-1 rounded-m3-md border border-outline-variant bg-surface-dim px-3 text-sm text-on-surface"
                  >
                    <option value="">{t("devices.edit.pickNetwork")}</option>
                    {addableNetworks.map((n) => (
                      <option key={n.id} value={n.id}>
                        {n.name} ({n.subnet})
                      </option>
                    ))}
                  </select>
                  <div role="radiogroup" aria-label={t("devices.edit.accessAction")} className="flex gap-1">
                    {(["allow", "deny"] as const).map((action) => (
                      <button
                        key={action}
                        type="button"
                        role="radio"
                        aria-checked={addAction === action}
                        onClick={() => setAddAction(action)}
                        className={cn(
                          "min-h-11 rounded-m3-md px-3 text-xs font-bold",
                          addAction === action
                            ? "bg-primary-container text-on-primary-container"
                            : "text-on-surface-variant hover:bg-surface-2",
                        )}
                      >
                        {t(action === "allow" ? "devices.edit.allow" : "devices.edit.deny")}
                      </button>
                    ))}
                  </div>
                </div>
                <Input
                  value={addReason}
                  placeholder={t("devices.edit.reasonPlaceholder")}
                  aria-label={t("devices.edit.reason")}
                  onChange={(e) => setAddReason(e.target.value)}
                />
                <button
                  type="button"
                  disabled={addNetwork === ""}
                  onClick={() => {
                    const network = lanNetworks.find((n) => n.id === addNetwork);
                    if (!network) return;
                    setOverrides((cur) => [
                      ...cur,
                      {
                        network_id: network.id,
                        network_name: network.name,
                        subnet: network.subnet,
                        action: addAction,
                        reason: addReason.trim() || undefined,
                      },
                    ]);
                    setAddNetwork("");
                    setAddReason("");
                  }}
                  className="flex min-h-11 items-center justify-center gap-2 rounded-full bg-primary text-sm font-bold text-on-primary disabled:opacity-50"
                >
                  <Plus className="size-4" aria-hidden />
                  {t("devices.edit.addAccess")}
                </button>
              </div>
            )}
          </Section>
        </div>

        {error && (
          <p role="alert" className="rounded-m3-md border border-danger/30 bg-danger/5 px-4 py-3 text-sm text-danger">
            {error}
          </p>
        )}
        {notice && (
          <p
            role="status"
            className="rounded-m3-md border border-warning/30 bg-warning/5 px-4 py-3 text-sm font-semibold text-warning"
          >
            {notice}
          </p>
        )}

        <DialogFooter>
          <button
            type="button"
            onClick={() => onOpenChange(false)}
            className="min-h-11 rounded-full border border-outline px-5 text-sm font-semibold text-on-surface hover:bg-surface-2"
          >
            {t("devices.confirm.cancel")}
          </button>
          <button
            type="button"
            onClick={() => void save()}
            disabled={busy}
            className="min-h-11 rounded-full bg-primary px-5 text-sm font-bold text-on-primary disabled:opacity-60"
          >
            {busy ? t("devices.edit.saving") : t("devices.edit.save")}
          </button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
