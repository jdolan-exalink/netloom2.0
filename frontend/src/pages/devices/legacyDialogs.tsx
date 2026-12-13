// 1.x dialogs and wizards moved verbatim from PeersPage.tsx (fase 2). Restyle later.
import { isAxiosError } from "axios";
import { useAuth } from "@/contexts/AuthContext";
import { useState, useEffect, useRef } from "react";
import { useTranslation, Trans } from "react-i18next";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { peersApi } from "@/api/peers";
import { networksApi, groupsApi } from "@/api/networks";
import { useForm, useFieldArray } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Switch } from "@/components/ui/switch";
import { formatHandshake, formatBytes } from "@/lib/utils";
import { copyText } from "@/lib/clipboard";
import { Apple, Building2, Check, ChevronLeft, ChevronRight, Download, Laptop, Monitor, Pencil, Plus, QrCode, RotateCcw, Router, Server, Smartphone, Trash2, User, Users } from "lucide-react";
import type { Peer } from "@/types/peer";
import { OverlaySelect } from "@/pages/overlays/OverlaySelect";

type PeerConfigFormat = "standard" | "mikrotik" | "opnsense";

const FORMAT: Record<PeerConfigFormat, { url: (id: number) => string; suffix: string }> = {
  standard: { url: (id) => peersApi.configUrl(id), suffix: ".conf" },
  mikrotik: { url: (id) => peersApi.mikrotikConfigUrl(id), suffix: "-mikrotik.txt" },
  opnsense: { url: (id) => peersApi.opnsenseConfigUrl(id), suffix: "-opnsense.sh" },
};

export async function downloadPeerConfigFile(peer: Peer, format: PeerConfigFormat): Promise<void> {
  const { url, suffix } = FORMAT[format];
  const response = await fetch(url(peer.id), { credentials: "include" });
  if (!response.ok) {
    const text = await response.text();
    throw new Error(text || `HTTP ${response.status}`);
  }

  const filename = `${peer.name}${suffix}`;
  const blob = await response.blob();
  const objectUrl = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = objectUrl;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(objectUrl);
}

/**
 * Fetch a generated command script and put it on the clipboard instead of saving a file:
 * the scripts carry the private key, so they should not stay in a downloads folder.
 */
export async function copyPeerCommands(peer: Peer, format: "mikrotik" | "opnsense"): Promise<boolean> {
  const url = format === "mikrotik"
    ? peersApi.mikrotikConfigUrl(peer.id)
    : peersApi.opnsenseConfigUrl(peer.id);

  const response = await fetch(url, { credentials: "include" });
  if (!response.ok) {
    const text = await response.text();
    throw new Error(text || `HTTP ${response.status}`);
  }
  return copyText(await response.text());
}

export function PeerStatusDot({ peer }: { peer: Peer }) {
  const { t } = useTranslation();
  if (peer.is_system) {
    return (
      <div className="flex items-center justify-center">
        <span
          className="h-3 w-3 rounded-full bg-green-500 inline-block"
          title={t("wizards.status.serverOnline")}
          style={{ animation: "statusPulse 2s ease-in-out infinite" }}
        />
      </div>
    );
  }

  const isOnline = peer.is_online;
  const syncStatus = peer.sync_status;

  if (isOnline && syncStatus === "yellow") {
    return (
      <div className="flex items-center justify-center">
        <span
          className="h-3 w-3 rounded-full inline-block"
          title={peer.sync_message || t("wizards.status.pendingConfirm")}
          style={{ animation: "trafficLight 6s ease-in-out infinite" }}
        />
      </div>
    );
  }

  const color = isOnline ? "bg-green-500" : "bg-red-500";
  const title = isOnline ? t("wizards.status.connected") : t("wizards.status.disconnected");

  return (
    <div className="flex items-center justify-center">
      <span
        className={`h-3 w-3 rounded-full ${color} inline-block`}
        title={title}
        style={{ animation: "statusPulse 2s ease-in-out infinite" }}
      />
    </div>
  );
}

export function QrCodeDialog({ peer, open, onOpenChange }: { peer: Peer | null; open: boolean; onOpenChange: (open: boolean) => void }) {
  const { t } = useTranslation();
  const [qrSrc, setQrSrc] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!peer || !open) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    setQrSrc(null);

    fetch(`/api/peers/${peer.id}/qrcode`, { credentials: "include" })
      .then(async (res) => {
        if (!res.ok) {
          const text = await res.text();
          throw new Error(text || `HTTP ${res.status}`);
        }
        return res.blob();
      })
      .then((blob) => {
        if (!cancelled) {
          setQrSrc(URL.createObjectURL(blob));
          setLoading(false);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err.message);
          setLoading(false);
        }
      });

    return () => { cancelled = true; };
  }, [peer?.id, open]);

  const copyCommands = async () => {
    if (!peer) return;
    try {
      const ok = await copyPeerCommands(peer, "mikrotik");
      if (!ok) {
        setError(t("wizards.copyFailed"));
        return;
      }
      setError(null);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2500);
    } catch (err) {
      setError(String(err));
    }
  };

  if (!peer) return null;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{t("wizards.qr.title", { name: peer.name })}</DialogTitle>
          <DialogDescription>{t("wizards.qr.description")}</DialogDescription>
        </DialogHeader>
        <div className="flex flex-col items-center gap-4 py-4">
          {loading && <p className="text-sm text-on-surface-variant">{t("wizards.qr.loading")}</p>}
          {error && <p className="text-sm text-danger">{error}</p>}
          {qrSrc && <img src={qrSrc} alt={t("wizards.qr.alt")} className="max-w-xs border rounded" />}
          <div className="flex flex-wrap justify-center gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => void downloadPeerConfigFile(peer, "standard")}
            >
              <Download className="h-4 w-4 mr-2" /> {t("wizards.confFile")}
            </Button>
            <Button variant="outline" size="sm" onClick={() => void copyCommands()}>
              {copied ? <Check className="h-4 w-4 mr-2" /> : <Router className="h-4 w-4 mr-2" />}
              {copied ? t("wizards.copied") : t("wizards.copyMikrotik")}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

export function ConfigSyncDialog({ peer, close }: { peer: Peer; close: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const { user } = useAuth();
  const [iface, setIface] = useState("");
  const [error, setError] = useState("");
  const ack = useMutation({ mutationFn: () => peersApi.acknowledgeConfig(peer.id, peer.config_revision), onSuccess: () => { qc.invalidateQueries({ queryKey: ["peers"] }); close(); } });
  const downloadUpdate = async () => {
    try {
      const response = await peersApi.updateMikrotik(peer.id, iface);
      const url = URL.createObjectURL(new Blob([response.data], { type: "text/plain" }));
      const a = document.createElement("a"); a.href = url; a.download = `netloom-${peer.id}-actualizar-rutas.txt`; a.click(); URL.revokeObjectURL(url);
      qc.invalidateQueries({ queryKey: ["peers"] });
    } catch (e) { setError(isAxiosError(e) ? String(e.response?.data?.detail ?? e.message) : String(e)); }
  };
  return (
    <Dialog open onOpenChange={(v) => { if (!v) close(); }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t("wizards.sync.title", { revision: peer.config_revision, name: peer.name })}</DialogTitle>
          <DialogDescription>{peer.sync_message}</DialogDescription>
        </DialogHeader>

        <ol className="list-inside list-decimal space-y-1 text-sm text-on-surface-variant">
          <li>{t("wizards.sync.step1")}</li>
          <li>{t("wizards.sync.step2")}</li>
          <li>{t("wizards.sync.step3")}</li>
        </ol>

        <Button variant="outline" onClick={() => void downloadPeerConfigFile(peer, "standard")}>
          <Download className="mr-2 h-4 w-4" aria-hidden /> {t("wizards.sync.download")}
        </Button>

        {peer.peer_type === "branch_office" && (
          <div className="space-y-2 rounded-md border border-outline-variant p-3">
            <Label htmlFor={`iface-${peer.id}`}>{t("wizards.sync.ifaceLabel")}</Label>
            <Input
              id={`iface-${peer.id}`}
              value={iface}
              onChange={(e) => setIface(e.target.value)}
              placeholder={t("wizards.sync.ifacePlaceholder")}
            />
            <Button variant="outline" onClick={() => void downloadUpdate()} disabled={!/^[a-zA-Z0-9_-]{1,32}$/.test(iface)}>
              {t("wizards.sync.downloadRoutes")}
            </Button>
            <p className="text-xs text-on-surface-variant">
              {t("wizards.sync.routesHint")}
            </p>
          </div>
        )}

        {(error || ack.error) && (
          <p role="alert" className="text-sm text-danger">
            {error || (isAxiosError(ack.error) ? String(ack.error.response?.data?.detail ?? ack.error.message) : String(ack.error))}
          </p>
        )}

        {user?.is_admin && (
          <Button onClick={() => ack.mutate()} disabled={ack.isPending || peer.config_revision <= 0}>
            {t("wizards.sync.confirm", { revision: peer.config_revision })}
          </Button>
        )}
      </DialogContent>
    </Dialog>
  );
}

type WizardType = "roadwarrior" | "branch_office" | null;

const rwSchema = z.object({
  name: z.string().min(1, "wizards.validation.required"),
  username: z.string()
    .min(3, "wizards.validation.min3")
    .max(50, "wizards.validation.max50")
    .regex(/^[a-zA-Z0-9_-]+$/, "wizards.validation.usernameChars"),
  password: z.string().min(8, "wizards.validation.min8").or(z.literal("")).optional(),
  password_confirm: z.string().optional(),
  device_type: z.enum(["laptop", "ios", "android", "server"]),
  tunnel_mode: z.enum(["full", "split"]),
  network_id: z.coerce.number().optional().nullable(),
  overlay_id: z.coerce.number().optional().nullable(),
  dns: z.string().optional(),
  group_ids: z.array(z.coerce.number()),
  persistent_keepalive: z.coerce.number().default(25),
}).refine((data) => !data.password || data.password === data.password_confirm, {
  message: "wizards.validation.passwordMismatch",
  path: ["password_confirm"],
});

const boSchema = z.object({
  name: z.string().min(1, "wizards.validation.required"),
  device_type: z.enum(["router", "server"]),
  network_id: z.coerce.number().optional().nullable(),
  remote_subnets: z.array(z.object({ cidr: z.string().regex(/^\d+\.\d+\.\d+\.\d+\/\d+$/, "wizards.validation.invalidCidr") })).min(1),
  overlay_id: z.coerce.number().optional().nullable(),
  dns: z.string().optional(),
  group_ids: z.array(z.coerce.number()),
  persistent_keepalive: z.coerce.number().default(25),
});

type RWForm = z.infer<typeof rwSchema>;
type BOForm = z.infer<typeof boSchema>;

const deviceIcons: Record<string, React.ReactNode> = {
  laptop: <Laptop className="h-4 w-4" />,
  ios: <Smartphone className="h-4 w-4" />,
  android: <Smartphone className="h-4 w-4" />,
  router: <Router className="h-4 w-4" />,
  server: <Server className="h-4 w-4" />,
  user: <User className="h-4 w-4" />,
};

const osIcons: Record<string, React.ReactNode> = {
  windows: (
    <svg className="h-3.5 w-3.5" viewBox="0 0 24 24" fill="currentColor">
      <path d="M3 5.5l8-1.5v11l-8-1.5V5.5zm8 13l8-1.5v-11l-8 1.5v11zm0-14.5l8 1.5v11l-8-1.5V4zm0 14.5l8-1.5v-11l-8 1.5v11z"/>
    </svg>
  ),
  macos: <Apple className="h-3.5 w-3.5" />,
  linux: (
    <svg className="h-3.5 w-3.5" viewBox="0 0 24 24" fill="currentColor">
      <path d="M12 2C6.48 2 2 4.69 2 8c0 1.65.67 3.14 1.76 4.26l-1.76 5.74L9 16v3c0 1.1.9 2 2 2h4c1.1 0 2-.9 2-2v-3l2.82-1.26L20.24 12c1.09-1.12 1.76-2.61 1.76-4.26 0-3.31-4.48-6-10-6zm2 14h-4v-2h4v2zm-4-4V9l-2 1 2 1v5h4l-2-1z"/>
    </svg>
  ),
  android: (
    <svg className="h-3.5 w-3.5" viewBox="0 0 24 24" fill="currentColor">
      <path d="M17.6 9.48l1.84-3.18c.16-.31.04-.69-.26-.85c-.29-.15-.65-.06-.83.26l-1.59 2.76l-2.13-2.13c-.18-.18-.43-.28-.7-.28c-.28 0-.53.11-.71.29L8.52 9.68c-.18.18-.28.43-.28.71c0 .27.11.52.28.7l4.11 4.11c.18.18.43.28.7.28c.27 0 .52-.11.7-.28l3.47-6.08zM5.83 12.5c-.48.48-.77 1.12-.77 1.82c0 .7.29 1.34.77 1.82l2.17 2.17c.48.48 1.12.77 1.82.77c.7 0 1.34-.29 1.82-.77l2.17-2.17c.48-.48.77-1.12.77-1.82c0-.7-.29-1.34-.77-1.82l-2.17-2.17c-.48-.48-1.12-.77-1.82-.77c-.7 0-1.34.29-1.82.77L5.83 12.5z"/>
    </svg>
  ),
  ios: <Smartphone className="h-3.5 w-3.5" />,
};

export function RoadWarriorWizard({ onDone, onCancel }: { onDone: () => void; onCancel: () => void }) {
  const { t } = useTranslation();
  const [step, setStep] = useState(0);
  const [createdPeer, setCreatedPeer] = useState<Peer | null>(null);
  const [showQr, setShowQr] = useState(false);
  const [error, setError] = useState("");
  const defaultGroupApplied = useRef(false);

  const { data: networks = [] } = useQuery({ queryKey: ["networks"], queryFn: () => networksApi.list().then((r) => r.data) });
  const { data: groups = [] } = useQuery({ queryKey: ["groups"], queryFn: () => groupsApi.list().then((r) => r.data) });

  const { register, handleSubmit, watch, setValue, getValues, trigger, formState: { errors, isSubmitting } } = useForm<RWForm>({
    resolver: zodResolver(rwSchema),
    defaultValues: { device_type: "laptop", tunnel_mode: "split", group_ids: [], persistent_keepalive: 25 },
  });

  const selectedGroups = watch("group_ids") as number[];

  // Everyone starts in "All" unless the admin unchecks it.
  useEffect(() => {
    if (defaultGroupApplied.current) return;
    const all = groups.find((g) => g.name === "All");
    if (!all) return;
    defaultGroupApplied.current = true;
    if ((getValues("group_ids") ?? []).length === 0) {
      setValue("group_ids", [all.id]);
    }
  }, [groups, getValues, setValue]);

  const stepFields: Array<Array<keyof RWForm>> = [
    ["name", "username", "password", "password_confirm", "device_type", "tunnel_mode"],
    ["network_id", "overlay_id", "dns"],
    ["group_ids"],
  ];

  const goNext = async () => {
    setError("");
    const valid = await trigger(stepFields[step]);
    if (!valid) {
      setError(t("wizards.rw.fixFields"));
      return;
    }
    setStep((s) => s + 1);
  };

  const onSubmit = async (data: RWForm) => {
    setError("");
    try {
      const { password_confirm, ...payload } = data;
      const res = await peersApi.createRoadWarrior({
        ...payload,
        overlay_id: payload.overlay_id || null,
        password: payload.password || undefined,
      });
      setCreatedPeer(res.data);
      setStep(3);
    } catch (err) {
      setError(isAxiosError(err) ? String(err.response?.data?.detail ?? err.message) : String(err));
    }
  };

  const steps = [t("wizards.rw.steps.person"), t("wizards.rw.steps.network"), t("wizards.rw.steps.groups"), t("wizards.done")];

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm">{t("wizards.rw.title")}</CardTitle>
        <div className="text-sm text-on-surface-variant">
          <StepIndicator steps={steps} current={step} />
        </div>
      </CardHeader>
      <CardContent>
        {step < 3 ? (
          <form
            onSubmit={handleSubmit(onSubmit, (invalid) => {
              setError(t("wizards.rw.fixFieldsSubmit"));
              if (invalid.name || invalid.username || invalid.password || invalid.password_confirm) {
                setStep(0);
              } else if (invalid.network_id || invalid.dns) {
                setStep(1);
              }
            })}
          >
            {step === 0 && (
              <div className="space-y-3">
                <div className="space-y-1">
                  <Label htmlFor="rw-name">{t("wizards.rw.name")}</Label>
                  <Input id="rw-name" placeholder={t("wizards.rw.namePlaceholder")} {...register("name")} />
                  {errors.name && <p className="text-xs text-danger">{t(errors.name.message ?? "")}</p>}
                </div>
                <div className="space-y-1">
                  <Label htmlFor="rw-username">{t("wizards.rw.username")}</Label>
                  <Input id="rw-username" placeholder={t("wizards.rw.usernamePlaceholder")} autoComplete="off" {...register("username")} />
                  <p className="text-xs text-on-surface-variant">
                    {t("wizards.rw.usernameHint")}
                  </p>
                  {errors.username && <p className="text-xs text-danger">{t(errors.username.message ?? "")}</p>}
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div className="space-y-1">
                    <Label htmlFor="rw-password">{t("wizards.rw.password")}</Label>
                    <Input id="rw-password" type="password" autoComplete="new-password" placeholder={t("wizards.rw.passwordPlaceholder")} {...register("password")} />
                    <p className="text-xs text-on-surface-variant">{t("wizards.rw.passwordHint")}</p>
                    {errors.password && <p className="text-xs text-danger">{t(errors.password.message ?? "")}</p>}
                  </div>
                  <div className="space-y-1">
                    <Label htmlFor="rw-password-confirm">{t("wizards.rw.passwordConfirm")}</Label>
                    <Input id="rw-password-confirm" type="password" autoComplete="new-password" {...register("password_confirm")} />
                    {errors.password_confirm && <p className="text-xs text-danger">{t(errors.password_confirm.message ?? "")}</p>}
                  </div>
                </div>
                <div className="space-y-1">
                  <Label>{t("wizards.deviceType")}</Label>
                  <select className="flex h-9 w-full rounded-md border border-outline-variant bg-surface-dim px-3 py-1 text-sm" {...register("device_type")}>
                    <option value="laptop">{t("wizards.rw.laptop")}</option>
                    <option value="ios">iOS</option>
                    <option value="android">Android</option>
                    <option value="server">{t("wizards.server")}</option>
                  </select>
                </div>
                <div className="space-y-1">
                  <Label>{t("wizards.rw.tunnelMode")}</Label>
                  <select className="flex h-9 w-full rounded-md border border-outline-variant bg-surface-dim px-3 py-1 text-sm" {...register("tunnel_mode")}>
                    <option value="split">{t("wizards.rw.tunnelSplit")}</option>
                    <option value="full">{t("wizards.rw.tunnelFull")}</option>
                  </select>
                </div>
              </div>
            )}
            {step === 1 && (
              <div className="space-y-3">
                <OverlaySelect id="rw-overlay" field={register("overlay_id")} />
                <div className="space-y-1">
                  <Label>{t("wizards.lan")}</Label>
                  <p className="text-xs text-on-surface-variant">{t("wizards.lanHint")}</p>
                  <select className="flex h-9 w-full rounded-md border border-outline-variant bg-surface-dim px-3 py-1 text-sm" {...register("network_id")}>
                    <option value="">{t("wizards.noLan")}</option>
                    {networks.filter(n => n.network_type === "lan").map((n) => <option key={n.id} value={n.id}>{n.name} ({n.subnet})</option>)}
                  </select>
                  {errors.network_id && <p className="text-xs text-danger">{t(errors.network_id.message ?? "")}</p>}
                </div>
                <div className="space-y-1">
                  <Label>{t("wizards.dns")}</Label>
                  <Input placeholder="10.10.10.10" {...register("dns")} />
                </div>
              </div>
            )}
            {step === 2 && (
              <div className="space-y-3">
                <div>
                  <p className="text-sm text-on-surface-variant">{t("wizards.rw.groupsHint")}</p>
                  <p className="text-xs text-on-surface-variant">
                    {t("wizards.rw.allHint")}
                  </p>
                </div>
                <div className="space-y-2">
                  {groups.length === 0 ? (
                    <p className="text-sm text-on-surface-variant">{t("wizards.rw.noGroups")}</p>
                  ) : groups.map((g) => {
                    const checked = selectedGroups.includes(g.id);
                    return (
                      <label key={g.id} htmlFor={`rw-group-${g.id}`} className="flex items-center gap-2 cursor-pointer">
                        <input
                          id={`rw-group-${g.id}`}
                          type="checkbox"
                          aria-label={g.name}
                          checked={checked}
                          onChange={() => {
                            const next = checked
                              ? selectedGroups.filter((id) => id !== g.id)
                              : [...selectedGroups, g.id];
                            setValue("group_ids", next, { shouldValidate: true });
                          }}
                        />
                        <span className="text-sm font-mono">{g.name}</span>
                        {g.description && <span className="text-xs text-on-surface-variant">— {g.description}</span>}
                      </label>
                    );
                  })}
                </div>
              </div>
            )}

            {error && <p role="alert" className="mt-3 text-sm text-danger">{error}</p>}

            <div className="flex justify-between mt-4">
              <div>
                {step > 0 && <Button type="button" variant="outline" size="sm" onClick={() => setStep(step - 1)}><ChevronLeft className="h-4 w-4" /> {t("wizards.back")}</Button>}
              </div>
              <div className="flex gap-2">
                <Button type="button" variant="ghost" size="sm" onClick={onCancel}>{t("common.cancel")}</Button>
                {step < 2
                  ? <Button type="button" size="sm" onClick={() => void goNext()}>{t("wizards.next")} <ChevronRight className="h-4 w-4" /></Button>
                  : <Button type="submit" size="sm" disabled={isSubmitting}>{isSubmitting ? t("wizards.creating") : t("wizards.rw.submit")}</Button>
                }
              </div>
            </div>
          </form>
        ) : (
          createdPeer && (
            <div className="space-y-4">
              <div className="rounded-md bg-green-50 border border-green-200 px-4 py-3 text-sm text-green-800">
                <Trans
                  i18nKey="wizards.rw.created"
                  values={{ name: createdPeer.name, ip: createdPeer.assigned_ip }}
                  components={{ b: <strong />, code: <code /> }}
                />
                {createdPeer.owner && (
                  <Trans
                    i18nKey="wizards.rw.createdOwner"
                    values={{ owner: createdPeer.owner }}
                    components={{ code: <code /> }}
                  />
                )}
              </div>
              {createdPeer.owner && (
                <p className="text-xs text-on-surface-variant">
                  <Trans
                    i18nKey="wizards.rw.loginHint"
                    values={{ owner: createdPeer.owner }}
                    components={{ b: <strong /> }}
                  />
                </p>
              )}
              <div className="flex gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => void downloadPeerConfigFile(createdPeer, "standard")}
                >
                  <Download className="h-4 w-4" /> {t("wizards.confFile")}
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => void downloadPeerConfigFile(createdPeer, "mikrotik")}
                >
                  <Router className="h-4 w-4" /> MikroTik (.txt)
                </Button>
                <Button size="sm" variant="outline" onClick={() => setShowQr(true)}>
                  <QrCode className="h-4 w-4" /> {t("wizards.rw.viewQr")}
                </Button>
                <Button size="sm" onClick={onDone}>{t("wizards.done")}</Button>
              </div>
            </div>
          )
        )}
      </CardContent>
      <QrCodeDialog peer={createdPeer} open={showQr} onOpenChange={setShowQr} />
    </Card>
  );
}

// ─── Sitio Wizard ───────────────────────────────────────────────────

export function BranchOfficeWizard({ onDone, onCancel }: { onDone: () => void; onCancel: () => void }) {
  const { t } = useTranslation();
  const [step, setStep] = useState(0);
  const [createdPeer, setCreatedPeer] = useState<Peer | null>(null);
  const [copied, setCopied] = useState<"mikrotik" | "opnsense" | null>(null);
  const [copyError, setCopyError] = useState("");

  const copyCommands = async (format: "mikrotik" | "opnsense") => {
    if (!createdPeer) return;
    setCopyError("");
    try {
      const ok = await copyPeerCommands(createdPeer, format);
      if (!ok) {
        setCopyError(t("wizards.copyFailed"));
        return;
      }
      setCopied(format);
      window.setTimeout(() => setCopied(null), 2500);
    } catch (err) {
      setCopyError(isAxiosError(err) ? String(err.response?.data?.detail ?? err.message) : String(err));
    }
  };

  const { data: networks = [] } = useQuery({ queryKey: ["networks"], queryFn: () => networksApi.list().then((r) => r.data) });
  const { data: groups = [] } = useQuery({ queryKey: ["groups"], queryFn: () => groupsApi.list().then((r) => r.data) });

  const { register, handleSubmit, control, watch, setValue, formState: { errors, isSubmitting } } = useForm<BOForm>({
    resolver: zodResolver(boSchema),
    defaultValues: { device_type: "router", remote_subnets: [{ cidr: "" }], group_ids: [], persistent_keepalive: 25 },
  });

  const { fields, append, remove } = useFieldArray({ control, name: "remote_subnets" });
  const selectedGroups = watch("group_ids") as number[];

  const onSubmit = async (data: BOForm) => {
    const res = await peersApi.createBranchOffice({
      ...data,
      overlay_id: data.overlay_id || null,
      remote_subnets: data.remote_subnets.map((s) => s.cidr),
    });
    setCreatedPeer(res.data);
    setStep(3);
  };

  const steps = [t("wizards.bo.steps.data"), t("wizards.bo.steps.subnets"), t("wizards.bo.steps.groups"), t("wizards.done")];

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm">{t("wizards.bo.title")}</CardTitle>
        <div className="text-sm text-on-surface-variant"><StepIndicator steps={steps} current={step} /></div>
      </CardHeader>
      <CardContent>
        {step < 3 ? (
          <form onSubmit={handleSubmit(onSubmit)}>
            {step === 0 && (
              <div className="space-y-3">
                <div className="space-y-1">
                  <Label>{t("wizards.bo.name")}</Label>
                  <Input placeholder={t("wizards.bo.namePlaceholder")} {...register("name")} />
                  {errors.name && <p className="text-xs text-danger">{t(errors.name.message ?? "")}</p>}
                </div>
                <div className="space-y-1">
                  <Label>{t("wizards.deviceType")}</Label>
                  <select className="flex h-9 w-full rounded-md border border-outline-variant bg-surface-dim px-3 py-1 text-sm" {...register("device_type")}>
                    <option value="router">{t("wizards.bo.router")}</option>
                    <option value="server">{t("wizards.server")}</option>
                  </select>
                </div>
                <OverlaySelect id="bo-overlay" field={register("overlay_id")} />
                <div className="space-y-1">
                  <Label>{t("wizards.lan")}</Label>
                  <p className="text-xs text-on-surface-variant">{t("wizards.lanHint")}</p>
                  <select className="flex h-9 w-full rounded-md border border-outline-variant bg-surface-dim px-3 py-1 text-sm" {...register("network_id")}>
                    <option value="">{t("wizards.noLan")}</option>
                    {networks.filter(n => n.network_type === "lan").map((n) => <option key={n.id} value={n.id}>{n.name} ({n.subnet})</option>)}
                  </select>
                  {errors.network_id && <p className="text-xs text-danger">{t(errors.network_id.message ?? "")}</p>}
                </div>
              </div>
            )}
            {step === 1 && (
              <div className="space-y-3">
                <p className="text-sm text-on-surface-variant">{t("wizards.bo.subnetsHint")}</p>
                {fields.map((f, i) => (
                  <div key={f.id} className="flex gap-2">
                    <Input placeholder="192.168.50.0/24" {...register(`remote_subnets.${i}.cidr`)} />
                    {fields.length > 1 && (
                      <Button type="button" variant="ghost" size="icon" onClick={() => remove(i)}>
                        <Trash2 className="h-4 w-4" />
                      </Button>
                    )}
                  </div>
                ))}
                <Button type="button" variant="outline" size="sm" onClick={() => append({ cidr: "" })}>
                  <Plus className="h-4 w-4" /> {t("wizards.bo.addSubnet")}
                </Button>
                <div className="space-y-1">
                  <Label>{t("wizards.dns")}</Label>
                  <Input placeholder="10.10.10.10" {...register("dns")} />
                </div>
              </div>
            )}
            {step === 2 && (
              <div className="space-y-3">
                <p className="text-sm text-on-surface-variant">{t("wizards.bo.groupsHint")}</p>
                {/* Hidden input to register group_ids with react-hook-form */}
                <input type="hidden" {...register("group_ids")} />
                <div className="space-y-2">
                  {groups.length === 0 ? (
                    <p className="text-sm text-on-surface-variant">{t("wizards.bo.noGroups")}</p>
                  ) : groups.map((g) => {
                    const checked = selectedGroups.includes(g.id);
                    return (
                      <label key={g.id} className="flex items-center gap-2 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => {
                            const next = checked ? selectedGroups.filter((id) => id !== g.id) : [...selectedGroups, g.id];
                            setValue("group_ids", next);
                          }}
                        />
                        <span className="text-sm font-mono">{g.name}</span>
                      </label>
                    );
                  })}
                </div>
              </div>
            )}

            <div className="flex justify-between mt-4">
              <div>
                {step > 0 && <Button type="button" variant="outline" size="sm" onClick={() => setStep(step - 1)}><ChevronLeft className="h-4 w-4" /> {t("wizards.back")}</Button>}
              </div>
              <div className="flex gap-2">
                <Button type="button" variant="ghost" size="sm" onClick={onCancel}>{t("common.cancel")}</Button>
                {step < 2
                  ? <Button type="button" size="sm" onClick={() => setStep(step + 1)}>{t("wizards.next")} <ChevronRight className="h-4 w-4" /></Button>
                  : <Button type="submit" size="sm" disabled={isSubmitting}>{isSubmitting ? t("wizards.creating") : t("wizards.bo.submit")}</Button>
                }
              </div>
            </div>
          </form>
        ) : (
          createdPeer && (
            <div className="space-y-4">
              <div className="rounded-md bg-green-50 border border-green-200 px-4 py-3 text-sm text-green-800">
                <Trans
                  i18nKey="wizards.bo.created"
                  values={{ name: createdPeer.name, ip: createdPeer.assigned_ip }}
                  components={{ b: <strong />, code: <code /> }}
                />
              </div>
              <div>
                <p className="mb-2 text-xs font-semibold text-on-surface-variant">
                  {t("wizards.bo.copyHint")}
                </p>
                <div className="flex flex-wrap gap-2">
                  <Button size="sm" variant="outline" onClick={() => void copyCommands("mikrotik")}>
                    {copied === "mikrotik" ? <Check className="h-4 w-4" /> : <Router className="h-4 w-4" />}
                    {copied === "mikrotik" ? t("wizards.copied") : t("wizards.copyMikrotik")}
                  </Button>
                  <Button size="sm" variant="outline" onClick={() => void copyCommands("opnsense")}>
                    {copied === "opnsense" ? <Check className="h-4 w-4" /> : <Server className="h-4 w-4" />}
                    {copied === "opnsense" ? t("wizards.copied") : t("wizards.copyOpnsense")}
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => void downloadPeerConfigFile(createdPeer, "standard")}
                  >
                    <Download className="h-4 w-4" /> {t("wizards.confFile")}
                  </Button>
                </div>
                {copyError && <p className="mt-2 text-xs text-danger">{copyError}</p>}
                <p className="mt-2 text-[11px] text-muted-fg">
                  {t("wizards.bo.idempotentHint")}
                </p>
              </div>
              <div className="flex justify-end">
                <Button size="sm" onClick={onDone}>{t("wizards.done")}</Button>
              </div>
            </div>
          )
        )}
      </CardContent>
    </Card>
  );
}

export function StepIndicator({ steps, current }: { steps: string[]; current: number }) {
  return (
    <div className="flex items-center gap-2 mt-1">
      {steps.map((s, i) => (
        <div key={i} className="flex items-center gap-2">
          <span className={`text-xs px-2 py-0.5 rounded-full ${i === current ? "bg-primary text-on-primary" : i < current ? "bg-green-100 text-green-700" : "bg-surface-2 text-on-surface-variant"}`}>
            {s}
          </span>
          {i < steps.length - 1 && <span className="text-on-surface-variant">›</span>}
        </div>
      ))}
    </div>
  );
}
