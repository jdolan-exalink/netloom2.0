import { useState, useEffect } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { systemApi, type ServerConfigUpdate } from "@/api/system";
import { ThemePicker } from "@/components/ui/theme-picker";
import { LegacyHttpSwitch } from "@/pages/settings/LegacyHttpSwitch";
import { MeshSwitch } from "@/pages/settings/MeshSwitch";
import { FlowLogsSettings } from "@/pages/settings/FlowLogsSettings";
import { ApprovalSwitch } from "@/pages/settings/ApprovalSwitch";
import { SmtpSettings } from "@/pages/settings/SmtpSettings";
import { Input } from "@/components/ui/input";
import { KeyRound, SlidersHorizontal } from "lucide-react";
import { CopyButton, ConfirmDialog } from "./shared";

// ─── Server and network ───────────────────────────────────────────────────────

export function ServerPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();

  const normalizeServerConfigUpdate = (data: ServerConfigUpdate): ServerConfigUpdate => ({
    ...data,
    address: data.address?.trim() || undefined,
    endpoint: data.endpoint?.trim() || undefined,
    dns: data.dns?.trim() ? data.dns.trim() : null,
    post_up: data.post_up?.trim() ? data.post_up.trim() : null,
    post_down: data.post_down?.trim() ? data.post_down.trim() : null,
    vpn_domain: data.vpn_domain?.trim() ? data.vpn_domain.trim() : null,
  });

  // ── Data queries ──────────────────────────────────────────────────────────

  const { data: cfg, isLoading } = useQuery({
    queryKey: ["server-config"],
    queryFn: () => systemApi.getServerConfig().then((r) => r.data),
  });

  // ── Mutations ─────────────────────────────────────────────────────────────

  const updateCfg = useMutation({
    mutationFn: (data: ServerConfigUpdate) => systemApi.updateServerConfig(normalizeServerConfigUpdate(data)),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["server-config"] }),
  });

  const regenerateKey = useMutation({
    mutationFn: () => systemApi.regenerateKey(),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["server-config"] }),
  });

  // ── Server config form ────────────────────────────────────────────────────

  const {
    register: regCfg,
    handleSubmit: handleCfgSubmit,
    setValue: setCfgValue,
    watch: watchCfg,
    formState: { isDirty: cfgDirty },
    reset: resetCfg,
  } = useForm<ServerConfigUpdate>();

  useEffect(() => {
    if (cfg)
      resetCfg({
        endpoint: cfg.endpoint,
        listen_port: cfg.listen_port,
        dns: cfg.dns ?? "",
        mtu: cfg.mtu ?? 1420,
        address: cfg.address,
        vpn_domain: cfg.vpn_domain ?? "",
        admin_port: cfg.admin_port,
        api_http_port: cfg.api_http_port,
        api_https_port: cfg.api_https_port,
        api_http_enabled: cfg.api_http_enabled,
        mesh_enabled: cfg.mesh_enabled,
        device_approval_required: cfg.device_approval_required,
      });
  }, [cfg, resetCfg]);

  // ── Dialog states ─────────────────────────────────────────────────────────

  const [regenKeyDialog, setRegenKeyDialog] = useState(false);
  const [subnetDialog, setSubnetDialog] = useState<{ current: string; pending: string } | null>(null);
  const [portDialog, setPortDialog] = useState<{ pending: number } | null>(null);

  if (isLoading) return <p className="text-sm text-on-surface-variant">{t("common.loading")}</p>;
  if (!cfg) return null;

  return (
    <div className="pb-16 space-y-6">
      <div className="grid grid-cols-1 gap-6">
        {/* Server Config */}
        <section className="bg-surface-1 rounded-xl p-8 border border-outline-variant/10">
          <header className="mb-7">
            <h3 className="text-xl font-bold text-on-surface flex items-center gap-2">
              <SlidersHorizontal className="text-primary " aria-hidden />
              {t("settings.server.title")}
            </h3>
          </header>

          <form onSubmit={handleCfgSubmit((d) => updateCfg.mutate(d))} className="space-y-6">
            {/* Clave pública del servidor */}
            <div>
              <label className="block text-xs font-semibold text-on-surface-variant uppercase tracking-wider mb-2">
                {t("settings.server.publicKey")}
              </label>
              <div className="flex items-center gap-2">
                <code className="flex-1 bg-surface-2 px-4 py-3 rounded-lg font-mono text-sm text-on-surface break-all">
                  {cfg?.public_key ?? "—"}
                </code>
                <CopyButton value={cfg?.public_key ?? ""} />
                <button
                  type="button"
                  onClick={() => setRegenKeyDialog(true)}
                  className="flex items-center gap-1.5 text-xs font-semibold text-muted-fg hover:text-danger transition-colors ml-1 whitespace-nowrap"
                >
                  <KeyRound className="h-3.5 w-3.5" />{t("settings.server.regenerate")}</button>
              </div>
              {regenerateKey.isSuccess && (
                <p className="text-xs text-on-surface-variant font-medium mt-2 pl-1">{t("settings.server.keyRegenerated")}</p>
              )}
            </div>

            {/* Endpoint */}
            <div>
              <label className="block text-xs font-semibold text-on-surface-variant uppercase tracking-wider mb-2">
                {t("settings.server.endpoint")}
              </label>
              <Input
                {...regCfg("endpoint")}
                placeholder={t("settings.server.endpointPlaceholder")}
                className="max-w-md"
              />
            </div>

            {/* Puerto de escucha */}
            <div>
              <label className="block text-xs font-semibold text-on-surface-variant uppercase tracking-wider mb-2">
                {t("settings.server.listenPort")}
              </label>
              <Input
                {...regCfg("listen_port")}
                type="number"
                className="max-w-32"
              />
            </div>

            {/* DNS Servers */}
            <div>
              <label className="block text-xs font-semibold text-on-surface-variant uppercase tracking-wider mb-2">
                {t("settings.server.dns")}
              </label>
              <Input
                {...regCfg("dns")}
                placeholder="1.1.1.1, 8.8.8.8"
                className="max-w-md"
              />
              <p className="text-[11px] text-on-surface-variant mt-1">{t("settings.server.dnsHint")}</p>
            </div>

            {/* MTU */}
            <div>
              <label className="block text-xs font-semibold text-on-surface-variant uppercase tracking-wider mb-2">
                {t("settings.server.mtu")}
              </label>
              <Input
                {...regCfg("mtu")}
                type="number"
                placeholder="1420"
                className="max-w-32"
              />
            </div>

            {/* Subnet */}
            <div>
              <label className="block text-xs font-semibold text-on-surface-variant uppercase tracking-wider mb-2">
                {t("settings.server.subnet")}
              </label>
              <div className="flex items-center gap-3">
                <Input
                  {...regCfg("address")}
                  placeholder="10.169.0.1/24"
                  className="max-w-48 font-mono"
                  onChange={(e) => {
                    regCfg("address").onChange(e);
                    setSubnetDialog({ current: cfg?.address ?? "", pending: e.target.value });
                  }}
                />
                {subnetDialog && subnetDialog.pending !== subnetDialog.current && (
                  <button
                    type="button"
                    onClick={() => setSubnetDialog(null)}
                    className="text-xs text-danger hover:underline"
                  >{t("common.cancel")}</button>
                )}
              </div>
              <p className="text-[11px] text-on-surface-variant mt-1">{t("settings.server.subnetHint")}</p>
            </div>

            {/* Dominio VPN */}
            <div>
              <label className="block text-xs font-semibold text-on-surface-variant uppercase tracking-wider mb-2">
                {t("settings.server.vpnDomain")}
              </label>
              <Input
                {...regCfg("vpn_domain")}
                placeholder="example.vpn"
                className="max-w-md"
              />
              <p className="text-[11px] text-on-surface-variant mt-1">{t("settings.server.vpnDomainHint")}</p>
            </div>

            {/* Admin Port */}
            <div>
              <label className="block text-xs font-semibold text-on-surface-variant uppercase tracking-wider mb-2">
                {t("settings.server.adminPort")}
              </label>
              <Input
                {...regCfg("admin_port")}
                type="number"
                className="max-w-32"
              />
            </div>

            {/* API HTTP Port */}
            <div>
              <label className="block text-xs font-semibold text-on-surface-variant uppercase tracking-wider mb-2">
                {t("settings.server.apiHttpPort")}
              </label>
              <Input
                {...regCfg("api_http_port")}
                type="number"
                className="max-w-32"
              />
            </div>

            {/* Mesh (P2P) */}
            <MeshSwitch
              value={!!watchCfg("mesh_enabled")}
              onChange={(v) => setCfgValue("mesh_enabled", v, { shouldDirty: true })}
            />

            {/* Device approval: new devices and new keys wait for an admin */}
            <ApprovalSwitch
              value={!!watchCfg("device_approval_required")}
              onChange={(v) => setCfgValue("device_approval_required", v, { shouldDirty: true })}
            />

            {/* Legacy HTTP client API (7771): insecure, confirmed before enabling */}
            <LegacyHttpSwitch
              value={!!watchCfg("api_http_enabled")}
              port={Number(watchCfg("api_http_port")) || 7771}
              onChange={(v) => setCfgValue("api_http_enabled", v, { shouldDirty: true })}
            />

            {/* API HTTPS Port */}
            <div>
              <label className="block text-xs font-semibold text-on-surface-variant uppercase tracking-wider mb-2">
                {t("settings.server.apiHttpsPort")}
              </label>
              <Input
                {...regCfg("api_https_port")}
                type="number"
                className="max-w-32"
              />
              <p className="mt-1.5 text-xs text-on-surface-variant">
                {t("settings.server.apiHttpsHint")}
              </p>
            </div>

            {/* Theme */}
            <div className="flex items-center gap-4">
              <span className="text-xs font-semibold text-on-surface-variant uppercase tracking-wider">{t("settings.server.theme")}</span>
              <ThemePicker className="w-full max-w-sm" />
            </div>

            {/* Save */}
            <div className="flex items-center gap-4 pt-2">
              <button
                type="submit"
                disabled={updateCfg.isPending || !cfgDirty}
                className="bg-primary text-on-primary font-bold py-3 px-8 rounded-full shadow-lg shadow-primary/20 hover:scale-[1.02] active:scale-[0.98] transition-all disabled:opacity-50 disabled:scale-100"
              >
                {updateCfg.isPending ? t("settings.server.saving") : t("settings.server.save")}
              </button>
              {updateCfg.isSuccess && <span className="text-sm text-on-surface-variant font-medium">{t("settings.saved")}</span>}
              {updateCfg.isError && <span className="text-sm text-danger">{t("settings.saveError")}</span>}
            </div>
          </form>
        </section>

        {/* Flow logs: separate save, they are not part of the WireGuard config */}
        <section className="bg-surface-1 rounded-xl p-8 border border-outline-variant/10">
          <FlowLogsSettings />
        </section>
        {/* Outgoing email (invitations): separate save, optional */}
        <section className="bg-surface-1 rounded-xl p-8 border border-outline-variant/10">
          <SmtpSettings />
        </section>
        {/* Device posture moved to Acceso → Postura */}
        <p className="rounded-xl border border-outline-variant px-4 py-3 text-sm text-on-surface-variant">
          {t("settings.posture.moved")}{" "}
          <Link to="/posture" className="font-semibold text-primary underline-offset-2 hover:underline">{t("settings.posture.movedLink")}</Link>
        </p>
      </div>

      <ConfirmDialog
        open={regenKeyDialog}
        onOpenChange={setRegenKeyDialog}
        title={t("settings.server.regenTitle")}
        description={t("settings.server.regenDesc")}
        onConfirm={() => regenerateKey.mutate()}
        confirmLabel={t("settings.server.regenConfirm")}
        danger
      />

      <ConfirmDialog
        open={!!subnetDialog}
        onOpenChange={(v) => !v && setSubnetDialog(null)}
        title={t("settings.server.subnetTitle")}
        description={
          <>
            {t("settings.server.subnetBody")}
            <br />
            <br />
            {t("settings.server.newSubnet")}{" "}
            <code className="font-mono text-primary">{subnetDialog?.pending}</code>
          </>
        }
        onConfirm={() => {
          if (subnetDialog) updateCfg.mutate({ address: subnetDialog.pending });
        }}
        confirmLabel={t("settings.server.subnetConfirm")}
        danger
      />

      <ConfirmDialog
        open={!!portDialog}
        onOpenChange={(v) => !v && setPortDialog(null)}
        title={t("settings.server.portTitle")}
        description={
          <>
            {t("settings.server.portBody")}
            <br />
            <br />
            {t("settings.server.newPort")}{" "}
            <code className="font-mono text-primary">{portDialog?.pending}</code>
          </>
        }
        onConfirm={() => {
          if (portDialog) updateCfg.mutate({ listen_port: portDialog.pending });
        }}
        confirmLabel={t("settings.server.portConfirm")}
        danger
      />
    </div>
  );
}
