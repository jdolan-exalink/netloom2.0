import { useState, useEffect } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { Trans, useTranslation } from "react-i18next";
import { systemApi, type ServerConfigUpdate, type ADConfigUpdate, type ADGroupMapping, type ADGroupMappingCreate, type ADGroupFromAD } from "@/api/system";
import { speedTestApi } from "@/api/speedtest";
import { groupsApi } from "@/api/networks";
import { authApi } from "@/api/auth";
import { ThemePicker } from "@/components/ui/theme-picker";
import { LegacyHttpSwitch } from "@/pages/settings/LegacyHttpSwitch";
import { MeshSwitch } from "@/pages/settings/MeshSwitch";
import { cn } from "@/lib/utils";
import { useToast } from "@/components/ui/toast";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { ArrowDownToLine, ArrowUpToLine, Check, Clock, CloudUpload, Copy, Cpu, Download, FolderSync, Gauge, HardDrive, KeyRound, Link, MemoryStick, Plus, RefreshCw, Search, SlidersHorizontal, Trash2, TriangleAlert, Upload, Users, X, Zap, type LucideIcon } from "lucide-react";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

// ─── AD Configuration Tab ───────────────────────────────────────────────────────

function ADConfigurationTab() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const { data: adConfig } = useQuery({
    queryKey: ["ad-config"],
    queryFn: () => systemApi.getADConfig().then((r) => r.data),
  });

  const { data: adGroups = [] } = useQuery({
    queryKey: ["ad-groups-from-server"],
    queryFn: () => systemApi.getADGroupsFromServer().then((r) => r.data.groups),
    enabled: !!adConfig?.ad_enabled,
  });

  const { data: mappings = [] } = useQuery({
    queryKey: ["ad-group-mappings"],
    queryFn: () => systemApi.getADGroupMappings().then((r) => r.data),
  });

  const { data: netloomGroups = [] } = useQuery({
    queryKey: ["netloom-groups"],
    queryFn: () => groupsApi.list().then((r) => r.data),
  });

  const {
    register: regAD,
    handleSubmit: handleADSubmit,
    setValue: setADValue,
    watch: watchAD,
    reset: resetAD,
  } = useForm<ADConfigUpdate>();

  useEffect(() => {
    if (adConfig) {
      resetAD({
        ad_enabled: adConfig.ad_enabled,
        ad_server: adConfig.ad_server ?? "",
        ad_server_backup: adConfig.ad_server_backup ?? "",
        ad_base_dn: adConfig.ad_base_dn ?? "",
        ad_bind_dn: adConfig.ad_bind_dn ?? "",
        ad_user_filter: adConfig.ad_user_filter ?? "",
        ad_group_filter: adConfig.ad_group_filter ?? "",
        ad_use_ssl: adConfig.ad_use_ssl,
        ad_require_membership: adConfig.ad_require_membership,
      });
    }
  }, [adConfig, resetAD]);

  const updateAD = useMutation({
    mutationFn: (data: ADConfigUpdate) => systemApi.updateADConfig(data),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["ad-config"] }),
  });

  const testConnection = useMutation({
    mutationFn: () => systemApi.testADConnection(),
  });

  const refreshADGroups = useMutation({
    mutationFn: () => {
      console.log("Refreshing AD groups...");
      return systemApi.getADGroupsFromServer();
    },
    onSuccess: (res) => {
      console.log("AD Groups response:", res.data);
      qc.setQueryData(["ad-groups-from-server"], res.data.groups);
      setRefreshSuccess(t("settings.ad.groupsFound", { count: res.data.groups.length }));
      setTimeout(() => setRefreshSuccess(null), 3000);
    },
    onError: (err) => {
      console.log("AD Groups error:", err);
      setRefreshSuccess(t("settings.ad.groupsReadError"));
      setTimeout(() => setRefreshSuccess(null), 3000);
    },
  });

  const createMapping = useMutation({
    mutationFn: (data: ADGroupMappingCreate) => systemApi.createADGroupMapping(data),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["ad-group-mappings"] }),
  });

  const deleteMapping = useMutation({
    mutationFn: (id: number) => systemApi.deleteADGroupMapping(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["ad-group-mappings"] }),
  });

  const createNetloomGroup = useMutation({
    mutationFn: (data: { name: string; description?: string }) => groupsApi.create(data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["netloom-groups"] });
      setShowNewGroupDialog(false);
      setNewGroupName("");
    },
  });

  const [showMappingForm, setShowMappingForm] = useState(false);
  const [newMapping, setNewMapping] = useState<{ ad_group_dn: string; ad_group_name: string; netloom_group_id: number } | null>(null);
  const [mappingSuccess, setMappingSuccess] = useState(false);
  const [refreshSuccess, setRefreshSuccess] = useState<string | null>(null);
  const [adGroupSearch, setAdGroupSearch] = useState("");
  const [showNewGroupDialog, setShowNewGroupDialog] = useState(false);
  const [newGroupName, setNewGroupName] = useState("");
  const [mappingToDelete, setMappingToDelete] = useState<ADGroupMapping | null>(null);

  const handleCreateMapping = () => {
    if (newMapping) {
      createMapping.mutate(newMapping, {
        onSuccess: () => {
          setShowMappingForm(false);
          setNewMapping(null);
          setMappingSuccess(true);
          setTimeout(() => setMappingSuccess(false), 3000);
        },
      });
    }
  };

  if (!adConfig) return <p className="text-sm text-on-surface-variant">{t("common.loading")}</p>;

  return (
    <div className="space-y-6">
      {/* AD Enable/Disable */}
      <section className="bg-surface-1 rounded-xl p-8 border border-outline-variant/10">
        <header className="mb-6">
          <h3 className="text-xl font-bold text-on-surface flex items-center gap-2">
            <Users className="h-5 w-5 text-primary" />
            {t("settings.ad.title")}
          </h3>
          <p className="text-sm text-on-surface-variant mt-1">
            {t("settings.ad.subtitle")}
          </p>
        </header>

        <form onSubmit={handleADSubmit((d) => updateAD.mutate(d))} className="space-y-6">
          {/* Enable AD */}
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setADValue("ad_enabled", !watchAD("ad_enabled"))}
              className={cn(
                "relative inline-flex h-6 w-11 items-center rounded-full transition-colors",
                watchAD("ad_enabled") ? "bg-primary" : "bg-surface-2"
              )}
            >
              <span
                className={cn(
                  "inline-block h-4 w-4 transform rounded-full bg-white transition-transform",
                  watchAD("ad_enabled") ? "translate-x-6" : "translate-x-1"
                )}
              />
            </button>
            <span className="text-sm font-medium">{t("settings.ad.enable")}</span>
          </div>

          {watchAD("ad_enabled") && (
            <>
              {/* AD Server URL */}
              <div>
                <label className="block text-xs font-semibold text-on-surface-variant uppercase tracking-wider mb-2">
                  {t("settings.ad.serverPrimary")}
                </label>
                <Input
                  {...regAD("ad_server")}
                  placeholder="ldaps://192.168.1.10:636"
                  className="max-w-md"
                />
              </div>

              {/* AD Server Backup URL */}
              <div>
                <label className="block text-xs font-semibold text-on-surface-variant uppercase tracking-wider mb-2">
                  {t("settings.ad.serverBackup")}
                </label>
                <Input
                  {...regAD("ad_server_backup")}
                  placeholder={t("settings.ad.serverBackupPlaceholder")}
                  className="max-w-md"
                />
              </div>

              {/* Base DN */}
              <div>
                <label className="block text-xs font-semibold text-on-surface-variant uppercase tracking-wider mb-2">
                  {t("settings.ad.baseDn")}
                </label>
                <Input
                  {...regAD("ad_base_dn")}
                  placeholder="DC=empresa,DC=local"
                  className="max-w-md"
                />
              </div>

              {/* Bind DN - Formato DOMAIN\username */}
              <div>
                <label className="block text-xs font-semibold text-on-surface-variant uppercase tracking-wider mb-2">
                  {t("settings.ad.bindUser")}
                </label>
                <Input
                  {...regAD("ad_bind_dn")}
                  placeholder="EMPRESA\Administrador"
                  className="max-w-md"
                />
                <p className="text-[11px] text-on-surface-variant mt-1">{t("settings.ad.bindUserHint")}</p>
              </div>

              {/* Contraseña de bind */}
              <div>
                <label className="block text-xs font-semibold text-on-surface-variant uppercase tracking-wider mb-2">
                  {t("settings.ad.bindPassword")}
                </label>
                <Input
                  {...regAD("ad_bind_password")}
                  type="password"
                  placeholder="••••••••••••"
                  className="max-w-md"
                />
              </div>

              {/* Filtro de usuarios - Opciones predefinidas */}
              <div>
                <label className="block text-xs font-semibold text-on-surface-variant uppercase tracking-wider mb-2">
                  {t("settings.ad.userFilter")}
                </label>
                <select
                  {...regAD("ad_user_filter")}
                  className="w-full max-w-md h-10 px-3 rounded-lg border border-outline-variant bg-surface-dim focus-visible:ring-2 focus-visible:ring-primary"
                >
                  <option value="(sAMAccountName={username})">{t("settings.ad.filterDefault")}</option>
                  <option value="(userPrincipalName={username})">{t("settings.ad.filterUpn")}</option>
                  <option value="(mail={username})">{t("settings.ad.filterMail")}</option>
                  <option value="(employeeId={username})">{t("settings.ad.filterEmployee")}</option>
                  <option value="(sAMAccountName=*{username}*)">{t("settings.ad.filterContains")}</option>
                </select>
                <p className="text-[11px] text-on-surface-variant mt-1">{t("settings.ad.filterHint")}</p>
              </div>

              {/* Use SSL */}
              <div className="flex items-center gap-3">
                <button
                  type="button"
                  onClick={() => setADValue("ad_use_ssl", !watchAD("ad_use_ssl"))}
                  className={cn(
                    "relative inline-flex h-6 w-11 items-center rounded-full transition-colors",
                    watchAD("ad_use_ssl") ? "bg-primary" : "bg-surface-2"
                  )}
                >
                  <span
                    className={cn(
                      "inline-block h-4 w-4 transform rounded-full bg-white transition-transform",
                      watchAD("ad_use_ssl") ? "translate-x-6" : "translate-x-1"
                    )}
                  />
                </button>
                <span className="text-sm font-medium">{t("settings.ad.useSsl")}</span>
              </div>

              {/* Require Membership */}
              <div className="flex items-center gap-3">
                <button
                  type="button"
                  onClick={() => setADValue("ad_require_membership", !watchAD("ad_require_membership"))}
                  className={cn(
                    "relative inline-flex h-6 w-11 items-center rounded-full transition-colors",
                    watchAD("ad_require_membership") ? "bg-primary" : "bg-surface-2"
                  )}
                >
                  <span
                    className={cn(
                      "inline-block h-4 w-4 transform rounded-full bg-white transition-transform",
                      watchAD("ad_require_membership") ? "translate-x-6" : "translate-x-1"
                    )}
                  />
                </button>
                <span className="text-sm font-medium">{t("settings.ad.requireMembership")}</span>
                <span className="text-xs text-on-surface-variant">{t("settings.ad.requireMembershipHint")}</span>
              </div>

              {/* Test Connection */}
              <div className="flex items-center gap-4 pt-2">
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => testConnection.mutate()}
                  disabled={testConnection.isPending}
                >
                  <Link className="h-4 w-4 mr-2" />
                  {testConnection.isPending ? t("settings.ad.testing") : t("settings.ad.test")}
                </Button>
                {testConnection.isSuccess && (
                  <span className={cn(
                    "text-sm font-medium",
                    testConnection.data.data?.success ? "text-on-surface-variant" : "text-danger"
                  )}>
                    {testConnection.data.data?.success ? testConnection.data.data.message : testConnection.data.data?.error}
                  </span>
                )}
              </div>
            </>
          )}

          {/* Save */}
          <div className="flex items-center gap-4 pt-2">
            <Button type="submit" disabled={updateAD.isPending}>
              {updateAD.isPending ? t("settings.ad.saving") : t("settings.ad.save")}
            </Button>
            {updateAD.isSuccess && <span className="text-sm text-on-surface-variant font-medium">{t("settings.saved")}</span>}
            {updateAD.isError && <span className="text-sm text-danger">{t("settings.saveError")}</span>}
          </div>
        </form>
      </section>

      {/* Mapeo de grupos */}
      {adConfig.ad_enabled && (
        <section className="bg-surface-1 rounded-xl p-8 border border-outline-variant/10">
          <header className="mb-6 flex items-center justify-between">
            <div>
              <h3 className="text-xl font-bold text-on-surface flex items-center gap-2">
                <FolderSync className="h-5 w-5 text-primary" />
                {t("settings.ad.mapping.title")}
              </h3>
              <p className="text-sm text-on-surface-variant mt-1">
                {t("settings.ad.mapping.subtitle")}
              </p>
            </div>
            <div className="flex gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => refreshADGroups.mutate()}
                disabled={refreshADGroups.isPending}
              >
                <RefreshCw className={cn("h-4 w-4 mr-2", refreshADGroups.isPending && "animate-spin")} />
                {t("settings.ad.mapping.refresh")}
              </Button>
              <Button size="sm" onClick={() => setShowMappingForm(true)}>
                <Plus className="h-4 w-4 mr-2" />
                {t("settings.ad.mapping.add")}
              </Button>
            </div>
          </header>

          {refreshSuccess && (
            <div className={cn(
              "mb-4 p-3 rounded-lg text-sm",
              refreshSuccess.startsWith("Falló")
                ? "bg-danger/10 text-danger"
                : "bg-on-surface-variant/10 text-on-surface-variant"
            )}>
              {refreshSuccess}
            </div>
          )}

          {mappingSuccess && (
            <div className="mb-4 p-3 bg-on-surface-variant/10 text-on-surface-variant rounded-lg text-sm">
              {t("settings.ad.mapping.created")}
            </div>
          )}

          {/* Mappings Table */}
          <div className="overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr className="border-b border-outline-variant/20">
                  <th className="text-left py-3 px-4 text-xs font-semibold text-on-surface-variant uppercase">{t("settings.ad.mapping.colAd")}</th>
                  <th className="text-left py-3 px-4 text-xs font-semibold text-on-surface-variant uppercase">{t("settings.ad.mapping.colNetloom")}</th>
                  <th className="text-center py-3 px-4 text-xs font-semibold text-on-surface-variant uppercase">{t("settings.ad.mapping.colEnabled")}</th>
                  <th className="text-center py-3 px-4 text-xs font-semibold text-on-surface-variant uppercase">{t("settings.ad.mapping.colActions")}</th>
                </tr>
              </thead>
              <tbody>
                {mappings.length === 0 ? (
                  <tr>
                    <td colSpan={4} className="py-8 text-center text-on-surface-variant">
                      {t("settings.ad.mapping.empty")}
                    </td>
                  </tr>
                ) : (
                  mappings.map((m) => (
                    <tr key={m.id} className="border-b border-outline-variant/10 hover:bg-surface-2/50">
                      <td className="py-3 px-4">
                        <div className="font-medium">{m.ad_group_name}</div>
                        <div className="text-xs text-on-surface-variant font-mono">{m.ad_group_dn}</div>
                      </td>
                      <td className="py-3 px-4">
                        <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium bg-primary/10 text-primary">
                          {m.netloom_group_name ?? t("settings.ad.mapping.groupFallback", { id: m.netloom_group_id })}
                        </span>
                      </td>
                      <td className="py-3 px-4 text-center">
                        <button
                          onClick={() => systemApi.updateADGroupMapping(m.id, { enabled: !m.enabled }).then(() => qc.invalidateQueries({ queryKey: ["ad-group-mappings"] }))}
                          className={cn(
                            "relative inline-flex h-5 w-9 items-center rounded-full transition-colors",
                            m.enabled ? "bg-primary" : "bg-surface-2"
                          )}
                        >
                          <span
                            className={cn(
                              "inline-block h-3 w-3 transform rounded-full bg-white transition-transform",
                              m.enabled ? "translate-x-5" : "translate-x-1"
                            )}
                          />
                        </button>
                      </td>
                      <td className="py-3 px-4 text-center">
                        <Button
                          variant="ghost"
                          size="icon"
                          className="h-8 w-8 text-danger hover:bg-danger/10"
                          aria-label={t("settings.ad.mapping.deleteAria", { name: m.ad_group_name })}
                          onClick={() => setMappingToDelete(m)}
                        >
                          <Trash2 className="h-4 w-4" />
                        </Button>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Add Mapping Dialog */}
      <Dialog open={showMappingForm} onOpenChange={(open) => { setShowMappingForm(open); if (!open) { setNewMapping(null); setAdGroupSearch(""); } }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("settings.ad.mapping.add")}</DialogTitle>
            <DialogDescription>
              {t("settings.ad.mapping.dialogDesc")}
            </DialogDescription>
          </DialogHeader>
          
          <div className="space-y-4 py-4">
            <div className="space-y-2">
              <label className="text-sm font-medium">{t("settings.ad.mapping.colAd")}</label>
              <div className="relative">
                <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-on-surface-variant" />
                <input
                  type="text"
                  placeholder={t("settings.ad.mapping.searchPlaceholder")}
                  value={adGroupSearch}
                  onChange={(e) => setAdGroupSearch(e.target.value)}
                  className="w-full h-10 pl-9 px-3 rounded-lg border border-outline-variant bg-surface-dim focus-visible:ring-2 focus-visible:ring-primary text-sm"
                />
              </div>
              <select
                className="w-full h-32 px-3 rounded-lg border border-outline-variant bg-surface-dim focus-visible:ring-2 focus-visible:ring-primary text-sm"
                size={8}
                onChange={(e) => {
                  const selected = adGroups.find(g => g.dn === e.target.value);
                  if (selected) {
                    setNewMapping({ ad_group_dn: selected.dn, ad_group_name: selected.name, netloom_group_id: newMapping?.netloom_group_id ?? 0 });
                  }
                }}
                value={newMapping?.ad_group_dn ?? ""}
              >
                {[...adGroups]
                  .filter(g =>
                    g.name.toLowerCase().includes(adGroupSearch.toLowerCase()) ||
                    g.sam_name.toLowerCase().includes(adGroupSearch.toLowerCase())
                  )
                  .sort((a, b) => a.name.localeCompare(b.name))
                  .map((g) => (
                    <option key={g.dn} value={g.dn}>{g.name} ({g.sam_name})</option>
                  ))}
              </select>
              {adGroupSearch && [...adGroups].filter(g =>
                g.name.toLowerCase().includes(adGroupSearch.toLowerCase()) ||
                g.sam_name.toLowerCase().includes(adGroupSearch.toLowerCase())
              ).length === 0 && (
                <p className="text-xs text-on-surface-variant">{t("settings.ad.mapping.noMatch", { query: adGroupSearch })}</p>
              )}
            </div>

            <div className="space-y-2">
              <label className="text-sm font-medium">{t("settings.ad.mapping.colNetloom")}</label>
              <div className="flex gap-2">
                <Select
                  value={newMapping?.netloom_group_id?.toString() ?? ""}
                  onValueChange={(value) => {
                    if (value === "__new__") {
                      setShowNewGroupDialog(true);
                      return;
                    }
                    if (newMapping) {
                      setNewMapping({ ...newMapping, netloom_group_id: parseInt(value) });
                    }
                  }}
                >
                  <SelectTrigger className="flex-1">
                    <SelectValue placeholder={t("settings.ad.mapping.selectPlaceholder")} />
                  </SelectTrigger>
                  <SelectContent>
                    {netloomGroups.map((g) => (
                      <SelectItem key={g.id} value={g.id.toString()}>{g.name}</SelectItem>
                    ))}
                    <SelectItem value="__new__">{t("settings.ad.mapping.createGroupOption")}</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </div>
          </div>

          <DialogFooter>
            <Button variant="outline" onClick={() => { setShowMappingForm(false); setNewMapping(null); setAdGroupSearch(""); }}>{t("common.cancel")}</Button>
            <Button
              onClick={handleCreateMapping}
              disabled={!newMapping?.ad_group_dn || !newMapping?.netloom_group_id || createMapping.isPending}
            >
              {createMapping.isPending ? t("settings.ad.mapping.creating") : t("settings.ad.mapping.create")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Create New NetLoom Group Dialog */}
      <Dialog open={showNewGroupDialog} onOpenChange={(open) => { setShowNewGroupDialog(open); if (!open) setNewGroupName(""); }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("settings.ad.newGroup.title")}</DialogTitle>
            <DialogDescription>
              {t("settings.ad.newGroup.desc")}
            </DialogDescription>
          </DialogHeader>
          
          <div className="py-4">
            <Input
              value={newGroupName}
              onChange={(e) => setNewGroupName(e.target.value)}
              placeholder={t("settings.ad.newGroup.placeholder")}
              onKeyDown={(e) => {
                if (e.key === "Enter" && newGroupName.trim()) {
                  createNetloomGroup.mutate({ name: newGroupName.trim() }, {
                    onSuccess: (res) => {
                      const newId = res.data.id;
                      setNewMapping((prev) => prev ? { ...prev, netloom_group_id: newId } : null);
                    },
                  });
                }
              }}
            />
          </div>

          <DialogFooter>
            <Button variant="outline" onClick={() => { setShowNewGroupDialog(false); setNewGroupName(""); }}>{t("common.cancel")}</Button>
            <Button
              onClick={() => {
                if (newGroupName.trim()) {
                  createNetloomGroup.mutate({ name: newGroupName.trim() }, {
                    onSuccess: (res) => {
                      const newId = res.data.id;
                      setNewMapping((prev) => prev ? { ...prev, netloom_group_id: newId } : null);
                    },
                  });
                }
              }}
              disabled={!newGroupName.trim() || createNetloomGroup.isPending}
            >
              {createNetloomGroup.isPending ? t("settings.ad.mapping.creating") : t("settings.ad.newGroup.create")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={mappingToDelete !== null}
        onOpenChange={(v) => !v && setMappingToDelete(null)}
        title={t("settings.ad.mapping.deleteTitle")}
        description={
          <Trans
            i18nKey="settings.ad.mapping.deleteBody"
            values={{
              adGroup: mappingToDelete?.ad_group_name,
              group: mappingToDelete?.netloom_group_name ?? t("settings.ad.mapping.deleteGroupFallback"),
            }}
            components={{ b: <strong /> }}
          />
        }
        confirmLabel={t("settings.ad.mapping.deleteConfirm")}
        danger
        onConfirm={() => mappingToDelete && deleteMapping.mutate(mappingToDelete.id)}
      />
    </div>
  );
}

// ─── Utilities ──────────────────────────────────────────────────────────────────

function formatUptime(seconds: number): string {
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const mins = Math.floor((seconds % 3600) / 60);
  if (days > 0) return `${days}d ${hours}h`;
  if (hours > 0) return `${hours}h ${mins}m`;
  return `${mins}m`;
}

// ─── Small reusable pieces ────────────────────────────────────────────────────

function CopyButton({ value }: { value: string }) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  return (
    <button
      onClick={() => {
        navigator.clipboard.writeText(value);
        setCopied(true);
        setTimeout(() => setCopied(false), 2000);
      }}
      className="p-1 rounded hover:bg-surface-1 text-muted-fg transition-colors"
      title={t("settings.copy")}
    >
      {copied ? <Check className="h-4 w-4 text-on-surface-variant" /> : <Copy className="h-4 w-4" />}
    </button>
  );
}

function ConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  onConfirm,
  confirmLabel,
  danger = false,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  title: string;
  description: React.ReactNode;
  onConfirm: () => void;
  confirmLabel?: string;
  danger?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription asChild>
            <div className="pt-1 text-sm text-on-surface-variant">{description}</div>
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>{t("common.cancel")}</Button>
          <Button
            variant={danger ? "destructive" : "default"}
            onClick={() => { onConfirm(); onOpenChange(false); }}
          >
            {confirmLabel ?? t("settings.confirm")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

// ─── Donut gauge ──────────────────────────────────────────────────────────────

function DonutGauge({ percent, colorClass, icon: Icon }: { percent: number; colorClass: string; icon: LucideIcon }) {
  const CIRC = 251.2;
  const dashOffset = CIRC * (1 - Math.min(100, Math.max(0, percent)) / 100);
  return (
    <div className="relative w-24 h-24 shrink-0">
      <svg className="w-full h-full -rotate-90" viewBox="0 0 96 96">
        <circle cx="48" cy="48" r="40" fill="transparent" strokeWidth="8"
          stroke="currentColor" className="text-surface-1" />
        <circle cx="48" cy="48" r="40" fill="transparent" strokeWidth="8"
          stroke="currentColor" strokeDasharray={CIRC} strokeDashoffset={dashOffset}
          strokeLinecap="round"
          className={`transition-all duration-700 ${colorClass}`} />
      </svg>
      <div className="absolute inset-0 flex items-center justify-center">
        <Icon className={`size-8 ${colorClass}`} aria-hidden />
      </div>
    </div>
  );
}

// ─── Sparkline bar chart ──────────────────────────────────────────────────────

function Sparkline({ data, colorClass }: { data: number[]; colorClass: string }) {
  const BARS = 12;
  const max = Math.max(...data, 1);
  const padded = [...Array(Math.max(0, BARS - data.length)).fill(0), ...data.slice(-BARS)];
  return (
    <div className="flex gap-0.5 items-end h-12 mt-3">
      {padded.map((v, i) => {
        const h = Math.max(3, Math.round((v / max) * 48));
        const opacity = v === 0 ? "opacity-10" : i === padded.length - 1 ? "opacity-100" : "opacity-50";
        return (
          <div
            key={i}
            className={`w-1 rounded-full ${colorClass} ${opacity} transition-all duration-300`}
            style={{ height: h }}
          />
        );
      })}
    </div>
  );
}

// ─── Password change form ─────────────────────────────────────────────────────

function PasswordChangeForm() {
  const { t } = useTranslation();
  const { register, handleSubmit, watch, reset, formState: { errors } } = useForm<{
    current_password: string;
    new_password: string;
    confirm_password: string;
  }>();
  const newPwd = watch("new_password");
  const [success, setSuccess] = useState(false);
  const [serverError, setServerError] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: ({ current_password, new_password }: { current_password: string; new_password: string }) =>
      authApi.changePassword(current_password, new_password),
    onSuccess: () => {
      setSuccess(true);
      setServerError(null);
      reset();
      setTimeout(() => setSuccess(false), 3000);
    },
    onError: (err: any) => {
      setServerError(err?.response?.data?.detail ?? t("settings.password.error"));
    },
  });

  return (
    <form
      onSubmit={handleSubmit((d) =>
        mutation.mutate({ current_password: d.current_password, new_password: d.new_password })
      )}
      className="space-y-5 max-w-lg"
    >
      <div className="space-y-1.5">
        <label className="text-xs font-bold uppercase tracking-wider text-on-surface-variant pl-1">
          {t("settings.password.current")}
        </label>
        <Input
          type="password"
          placeholder="••••••••••••"
          className="h-12 bg-surface border-none focus-visible:ring-primary"
          {...register("current_password", { required: true })}
        />
      </div>
      <div className="grid grid-cols-2 gap-4">
        <div className="space-y-1.5">
          <label className="text-xs font-bold uppercase tracking-wider text-on-surface-variant pl-1">
            {t("settings.password.new")}
          </label>
          <Input
            type="password"
            placeholder={t("settings.password.newPlaceholder")}
            className="h-12 bg-surface border-none focus-visible:ring-primary"
            {...register("new_password", { required: true, minLength: 8 })}
          />
          {errors.new_password?.type === "minLength" && (
            <p className="text-xs text-danger pl-1">{t("settings.password.minLength")}</p>
          )}
        </div>
        <div className="space-y-1.5">
          <label className="text-xs font-bold uppercase tracking-wider text-on-surface-variant pl-1">
            {t("settings.password.confirm")}
          </label>
          <Input
            type="password"
            placeholder={t("settings.password.confirmPlaceholder")}
            className="h-12 bg-surface border-none focus-visible:ring-primary"
            {...register("confirm_password", {
              required: true,
              validate: (v) => v === newPwd || t("settings.password.mismatch"),
            })}
          />
          {errors.confirm_password && (
            <p className="text-xs text-danger pl-1">{errors.confirm_password.message}</p>
          )}
        </div>
      </div>
      {serverError && <p className="text-sm text-danger">{serverError}</p>}
      <div className="pt-2 flex items-center gap-4">
        <button
          type="submit"
          disabled={mutation.isPending}
          className="bg-primary text-on-primary font-bold py-3 px-8 rounded-full shadow-lg shadow-primary/20 hover:scale-[1.02] active:scale-[0.98] transition-all disabled:opacity-60"
        >
          {mutation.isPending ? t("settings.password.updating") : t("settings.password.submit")}
        </button>
        {success && <span className="text-sm text-on-surface-variant font-medium">{t("settings.password.success")}</span>}
      </div>
    </form>
  );
}

// ─── Speed Test Tab ───────────────────────────────────────────────────────────

type TestPhase = "idle" | "ping" | "download" | "upload" | "done" | "error";
type TestMode = "full" | "ping" | "download" | "upload";

function SpeedTestTab() {
  const { t } = useTranslation();
  const [phase, setPhase] = useState<TestPhase>("idle");
  const [testMode, setTestMode] = useState<TestMode>("full");
  const [pingMs, setPingMs] = useState<number | null>(null);
  const [jitterMs, setJitterMs] = useState<number | null>(null);
  const [dlSpeed, setDlSpeed] = useState(0);
  const [ulSpeed, setUlSpeed] = useState(0);
  const [finalDl, setFinalDl] = useState(0);
  const [finalUl, setFinalUl] = useState(0);
  const [qualityScore, setQualityScore] = useState(0);
  const [qualityLabel, setQualityLabel] = useState("");
  const [gaugeValue, setGaugeValue] = useState(0);
  const [gaugeLabel, setGaugeLabel] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [isRunning, setIsRunning] = useState(false);

  const getScoreColor = (score: number) => {
    if (score >= 90) return "text-success";
    if (score >= 75) return "text-primary";
    if (score >= 50) return "text-yellow-500";
    if (score >= 25) return "text-orange-500";
    return "text-danger";
  };

  const calcQuality = (p: number, d: number, u: number): [number, string] => {
    let s = 100;
    if (p <= 20) s -= 0;
    else if (p <= 50) s -= 10;
    else if (p <= 100) s -= 25;
    else if (p <= 200) s -= 40;
    else s -= 60;

    if (d >= 100) s -= 0;
    else if (d >= 50) s -= 5;
    else if (d >= 10) s -= 15;
    else if (d >= 1) s -= 25;
    else s -= 35;

    if (u >= 50) s -= 0;
    else if (u >= 20) s -= 5;
    else if (u >= 5) s -= 15;
    else if (u >= 1) s -= 25;
    else s -= 30;

    s = Math.max(0, Math.min(100, s));
    const label =
      s >= 90
        ? t("settings.speedTest.quality.excellent")
        : s >= 75
          ? t("settings.speedTest.quality.good")
          : s >= 50
            ? t("settings.speedTest.quality.fair")
            : s >= 25
              ? t("settings.speedTest.quality.poor")
              : t("settings.speedTest.quality.bad");
    return [s, label];
  };

  const runPing = async () => {
    setPhase("ping");
    const pings: number[] = [];
    for (let i = 0; i < 20; i++) {
      const t0 = performance.now();
      await speedTestApi.ping();
      const elapsed = performance.now() - t0;
      pings.push(elapsed);
      setPingMs(Math.round(pings.reduce((a, b) => a + b, 0) / pings.length * 10) / 10);
      setGaugeValue(Math.round(elapsed));
      setGaugeLabel(t("settings.speedTest.gauge.ping"));
    }
    if (pings.length > 1) {
      const mean = pings.reduce((a, b) => a + b, 0) / pings.length;
      const jitter = Math.sqrt(pings.reduce((s, v) => s + (v - mean) ** 2, 0) / pings.length);
      setJitterMs(Math.round(jitter * 10) / 10);
    }
    return pingMs ?? 0;
  };

  const runDownload = async () => {
    setPhase("download");
    setDlSpeed(0);
    const dlSizes = [10_000_000, 100_000_000];
    let bestDl = 0;
    for (const size of dlSizes) {
      const t0 = performance.now();
      const res = await speedTestApi.download(size);
      const elapsed = (performance.now() - t0) / 1000;
      const bytes = (res.data as ArrayBuffer).byteLength;
      const mbps = (bytes * 8) / elapsed / 1_000_000;
      if (mbps > bestDl) bestDl = mbps;
      setDlSpeed(Math.round(mbps * 10) / 10);
      setGaugeValue(Math.round(mbps));
      setGaugeLabel(t("settings.speedTest.gauge.download"));
    }
    setFinalDl(Math.round(bestDl * 10) / 10);
    return bestDl;
  };

  const runUpload = async () => {
    setPhase("upload");
    setUlSpeed(0);
    const ulSizes = [10_000_000, 100_000_000];
    let bestUl = 0;
    for (const size of ulSizes) {
      const data = new ArrayBuffer(size);
      const t0 = performance.now();
      await speedTestApi.upload(data);
      const elapsed = (performance.now() - t0) / 1000;
      const mbps = (size * 8) / elapsed / 1_000_000;
      if (mbps > bestUl) bestUl = mbps;
      setUlSpeed(Math.round(mbps * 10) / 10);
      setGaugeValue(Math.round(mbps));
      setGaugeLabel(t("settings.speedTest.gauge.upload"));
    }
    setFinalUl(Math.round(bestUl * 10) / 10);
    return bestUl;
  };

  const runTest = async () => {
    setIsRunning(true);
    setPingMs(null);
    setJitterMs(null);
    setDlSpeed(0);
    setUlSpeed(0);
    setFinalDl(0);
    setFinalUl(0);
    setGaugeValue(0);
    setGaugeLabel("");
    setError(null);

    try {
      if (testMode === "ping") {
        await runPing();
        setPhase("done");
        setGaugeValue(pingMs ?? 0);
        setGaugeLabel(t("settings.speedTest.gauge.pingMs"));
      } else if (testMode === "download") {
        const bestDl = await runDownload();
        setPhase("done");
        setGaugeValue(Math.round(bestDl));
        setGaugeLabel("Mbps");
      } else if (testMode === "upload") {
        const bestUl = await runUpload();
        setPhase("done");
        setGaugeValue(Math.round(bestUl));
        setGaugeLabel("Mbps");
      } else {
        const p = await runPing();
        const d = await runDownload();
        const u = await runUpload();
        const [score, label] = calcQuality(p, d, u);
        setPhase("done");
        setQualityScore(score);
        setQualityLabel(label);
        setGaugeValue(score);
        setGaugeLabel(label);
      }
    } catch {
      setPhase("error");
      setError(t("settings.speedTest.error"));
    } finally {
      setIsRunning(false);
    }
  };

  const circumference = 2 * Math.PI * 120;
  const gaugeOffset = circumference - (gaugeValue / 200) * circumference;

  const showPhase = (p: string) => {
    if (testMode === "full") return true;
    if (testMode === "ping" && p === "ping") return true;
    if (testMode === "download" && p === "download") return true;
    if (testMode === "upload" && p === "upload") return true;
    return false;
  };

  return (
    <div className="flex flex-col items-center space-y-6 py-4">
      {/* Gauge */}
      <div className="relative w-64 h-64 md:w-80 md:h-80">
        <svg className="w-full h-full -rotate-90" viewBox="0 0 280 280">
          <circle
            cx="140" cy="140" r="120"
            fill="none"
            stroke="currentColor"
            strokeWidth="12"
            className="text-on-surface/5"
          />
          <circle
            cx="140" cy="140" r="120"
            fill="none"
            stroke="currentColor"
            strokeWidth="12"
            strokeDasharray={circumference}
            strokeDashoffset={gaugeOffset}
            strokeLinecap="round"
            className={cn(
              "transition-all duration-500",
              phase === "ping" ? "text-primary" :
              phase === "download" ? "text-success" :
              phase === "upload" ? "text-on-surface-variant" :
              phase === "done" ? getScoreColor(qualityScore) :
              "text-danger"
            )}
          />
        </svg>
        <div className="absolute inset-0 flex flex-col items-center justify-center">
          {phase === "idle" && (
            <>
              <Zap className="w-8 h-8 text-on-surface-variant mb-2" />
              <span className="text-sm text-on-surface-variant">{t("settings.speedTest.ready")}</span>
            </>
          )}
          {(phase === "ping" || phase === "download" || phase === "upload") && (
            <>
              <span className={cn(
                "text-4xl md:text-5xl font-bold",
                phase === "ping" ? "text-primary" :
                phase === "download" ? "text-success" : "text-on-surface-variant"
              )}>
                {gaugeValue}
              </span>
              <span className="text-sm text-on-surface-variant mt-1">
                {phase === "ping" ? "ms" : "Mbps"}
              </span>
              <span className="text-xs text-on-surface-variant/60 mt-1 uppercase tracking-wider">
                {gaugeLabel}
              </span>
            </>
          )}
          {phase === "done" && (
            <>
              <span className={cn("text-4xl md:text-5xl font-bold", getScoreColor(qualityScore))}>
                {qualityScore}
              </span>
              <span className="text-sm text-on-surface-variant mt-1">/ 100</span>
              <span className={cn("text-sm font-medium mt-1", getScoreColor(qualityScore))}>
                {qualityLabel}
              </span>
            </>
          )}
          {phase === "error" && (
            <>
              <span className="text-2xl font-bold text-danger">{t("settings.speedTest.errorTitle")}</span>
              <span className="text-xs text-on-surface-variant mt-1">{error}</span>
            </>
          )}
        </div>
      </div>

      {/* Phase indicator */}
      <div className="flex items-center gap-3">
        {(["ping", "download", "upload"] as const).map((p) => (
          <div key={p} className={cn("flex items-center gap-2", !showPhase(p) && "opacity-30")}>
            <div className={cn(
              "w-2 h-2 rounded-full",
              phase === p ? "bg-primary animate-pulse" :
              (p === "ping" && (phase === "download" || phase === "upload" || phase === "done")) ? "bg-success" :
              (p === "download" && (phase === "upload" || phase === "done")) ? "bg-on-surface-variant" :
              "bg-on-surface/10"
            )} />
            <span className={cn(
              "text-xs font-medium uppercase tracking-wider",
              phase === p ? "text-primary" :
              (p === "ping" && (phase === "download" || phase === "upload" || phase === "done")) ? "text-success" :
              (p === "download" && (phase === "upload" || phase === "done")) ? "text-on-surface-variant" :
              "text-on-surface-variant/40"
            )}>
              {t(`settings.speedTest.phase.${p}`)}
            </span>
          </div>
        ))}
      </div>

      {/* Results */}
      {(phase === "done" || phase === "error") && (
        <div className="grid grid-cols-3 gap-4 w-full max-w-lg">
          <div className="text-center">
            <p className="text-2xl font-bold text-primary">
              {pingMs !== null ? `${pingMs}` : "—"}
            </p>
            <p className="text-xs text-on-surface-variant">{t("settings.speedTest.msPing")}</p>
            {jitterMs !== null && (
              <p className="text-[10px] text-on-surface-variant/60">{t("settings.speedTest.jitter", { value: jitterMs })}</p>
            )}
          </div>
          <div className="text-center">
            <p className="text-2xl font-bold text-success">
              {finalDl > 0 ? `${finalDl}` : "—"}
            </p>
            <p className="text-xs text-on-surface-variant">{t("settings.speedTest.mbpsDown")}</p>
          </div>
          <div className="text-center">
            <p className="text-2xl font-bold text-on-surface-variant">
              {finalUl > 0 ? `${finalUl}` : "—"}
            </p>
            <p className="text-xs text-on-surface-variant">{t("settings.speedTest.mbpsUp")}</p>
          </div>
        </div>
      )}

      {/* Test mode selector + Run button */}
      <div className="flex items-center gap-3">
        <div className="flex gap-1 bg-surface-1 rounded-lg p-1">
          {([
            { value: "full" as TestMode, label: t("settings.speedTest.modeFull") },
            { value: "ping" as TestMode, label: t("settings.speedTest.phase.ping") },
            { value: "download" as TestMode, label: t("settings.speedTest.phase.download") },
            { value: "upload" as TestMode, label: t("settings.speedTest.phase.upload") },
          ]).map((m) => (
            <button
              key={m.value}
              onClick={() => setTestMode(m.value)}
              disabled={isRunning}
              className={cn(
                "px-3 py-1.5 rounded-md text-xs font-bold uppercase tracking-wider transition-all",
                testMode === m.value
                  ? "bg-primary-container text-on-primary-container"
                  : "text-outline-variant hover:text-on-surface-variant"
              )}
            >
              {m.label}
            </button>
          ))}
        </div>
        <button
          onClick={runTest}
          disabled={isRunning}
          className="px-6 py-2 bg-success text-on-success text-sm font-bold rounded-lg hover:opacity-90 transition-opacity flex items-center gap-2 disabled:opacity-50"
        >
          {isRunning ? (
            <>
              <RefreshCw className="w-4 h-4 animate-spin" />
              {t("settings.speedTest.testing")}
            </>
          ) : (
            <>
              <Zap className="w-4 h-4" />
              {t("settings.speedTest.start")}
            </>
          )}
        </button>
      </div>

      {/* Rerun button */}
      {(phase === "done" || phase === "error") && (
        <button
          onClick={runTest}
          className="px-6 py-2 bg-success text-on-success text-sm font-bold rounded-lg hover:opacity-90 transition-opacity flex items-center gap-2"
        >
          <RefreshCw className="w-4 h-4" />
          {t("settings.speedTest.rerun")}
        </button>
      )}

      {/* API Info */}
      <section className="w-full max-w-lg bg-surface-1 rounded-xl p-4 border border-outline-variant/10">
        <h4 className="text-sm font-bold text-on-surface mb-2 flex items-center gap-1">
          <Gauge className="w-3 h-3 text-primary" />
          {t("settings.speedTest.endpoints")}
        </h4>
        <div className="space-y-1">
          <p className="text-[10px] font-mono text-on-surface-variant">GET  /api/speedtest/ping</p>
          <p className="text-[10px] font-mono text-on-surface-variant">GET  /api/speedtest/download?size=N</p>
          <p className="text-[10px] font-mono text-on-surface-variant">POST /api/speedtest/upload</p>
        </div>
      </section>
    </div>
  );
}

// ─── Main component ───────────────────────────────────────────────────────────

export function SystemPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const toast = useToast();
  const [resetOnboardingOpen, setResetOnboardingOpen] = useState(false);
  const [activeTab, setActiveTab] = useState<"monitor" | "general" | "ad" | "test">("monitor");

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

  const { data: health } = useQuery({
    queryKey: ["health"],
    queryFn: () => systemApi.health().then((r) => r.data),
    refetchInterval: 10_000,
  });

  const { data: metrics } = useQuery({
    queryKey: ["system-metrics"],
    queryFn: () => systemApi.getMetrics().then((r) => r.data),
    refetchInterval: 3_000,
  });

  // Rolling history for sparklines
  const [ramHistory, setRamHistory] = useState<number[]>([]);
  const [cpuHistory, setCpuHistory] = useState<number[]>([]);
  const [diskHistory, setDiskHistory] = useState<number[]>([]);

  useEffect(() => {
    if (!metrics) return;
    setRamHistory((prev) => [...prev.slice(-19), metrics.ram_percent]);
    setCpuHistory((prev) => [...prev.slice(-19), metrics.cpu_percent]);
    setDiskHistory((prev) => [...prev.slice(-19), metrics.disk_percent]);
  }, [metrics]);

  // ── Mutations ─────────────────────────────────────────────────────────────

  const updateCfg = useMutation({
    mutationFn: (data: ServerConfigUpdate) => systemApi.updateServerConfig(normalizeServerConfigUpdate(data)),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["server-config"] }),
  });

  const applyConfig = useMutation({
    mutationFn: () => systemApi.applyConfig(),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["server-config"] });
      qc.invalidateQueries({ queryKey: ["health"] });
    },
  });

  const wgRestart = useMutation({
    mutationFn: () => systemApi.wgRestart(),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["health"] });
      qc.invalidateQueries({ queryKey: ["server-config"] });
    },
  });

  const regenerateKey = useMutation({
    mutationFn: () => systemApi.regenerateKey(),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["server-config"] }),
  });

  const exportBackup = useMutation({ mutationFn: () => systemApi.exportBackup() });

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
      });
  }, [cfg, resetCfg]);

  // ── Dialog states ─────────────────────────────────────────────────────────

  const [regenKeyDialog, setRegenKeyDialog] = useState(false);
  const [rebootDialog, setRebootDialog] = useState(false);
  const [subnetDialog, setSubnetDialog] = useState<{ current: string; pending: string } | null>(null);
  const [portDialog, setPortDialog] = useState<{ pending: number } | null>(null);
  const [backupDialog, setBackupDialog] = useState(false);
  const [restoreDialog, setRestoreDialog] = useState(false);
  const [restoreFile, setRestoreFile] = useState<File | null>(null);

  const restoreBackup = useMutation({
    mutationFn: async (file: File) => {
      await systemApi.importBackup(file);
    },
    onSuccess: () => {
      setRestoreDialog(false);
      setRestoreFile(null);
      toast({
        tone: "success",
        title: t("settings.backup.restored"),
        description: t("settings.backup.restoredDesc"),
      });
    },
    onError: (err: unknown) => {
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      toast({ tone: "error", title: t("settings.backup.restoreError"), description: detail ?? String(err) });
    },
  });

  if (isLoading) return <p className="text-sm text-on-surface-variant">{t("common.loading")}</p>;
  if (!cfg) return null;

  const wgUp = health?.wg_interface === "up";
  const dbOk = health?.db === "ok";

  // ── Render ────────────────────────────────────────────────────────────────

  return (
    <div className="pb-16 space-y-6">
      {/* Section switcher */}
      <div role="group" aria-label={t("settings.tabs.group")} className="inline-flex max-w-full flex-wrap gap-1 rounded-m3-xl border border-outline-variant bg-surface-1 p-1">
        {[
          { id: "monitor" as const, label: t("settings.tabs.monitor") },
          { id: "general" as const, label: t("settings.tabs.general") },
          { id: "test" as const, label: t("settings.tabs.test") },
          { id: "ad" as const, label: t("settings.tabs.ad") },
        ].map((tab) => (
          <button
            key={tab.id}
            type="button"
            aria-pressed={activeTab === tab.id}
            onClick={() => setActiveTab(tab.id)}
            className={cn(
              "min-h-11 rounded-m3-md px-5 text-sm font-semibold transition-colors focus-visible:ring-2 focus-visible:ring-primary focus-visible:outline-none",
              activeTab === tab.id
                ? "bg-primary text-on-primary"
                : "text-on-surface-variant hover:bg-surface-2 hover:text-on-surface",
            )}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {/* Tab Content */}
      {activeTab === "monitor" && (
        <section id="monitor">
          {/* Estado del servidor - full width */}
          <div className="bg-surface-1 rounded-xl p-5 md:p-7 border border-outline-variant/10 mb-6">
            <span className="text-[10px] font-bold uppercase tracking-widest text-on-surface-variant">
              {t("settings.system.serverStatus")}
            </span>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3 md:gap-4 mt-4">
              {/* Database */}
              <div className={cn(
                "flex flex-col items-center gap-1.5 md:gap-2 p-3 md:p-4 rounded-xl",
                dbOk ? "bg-success/10" : "bg-danger/10"
              )}>
                <div className={cn("w-2.5 h-2.5 md:w-3 md:h-3 rounded-full", dbOk ? "bg-success animate-pulse" : "bg-danger")} />
                <span className={cn("text-base md:text-lg font-bold", dbOk ? "text-success" : "text-danger")}>
                  {dbOk ? t("settings.system.ok") : t("settings.system.error")}
                </span>
                <span className="text-[10px] md:text-xs text-on-surface-variant">{t("settings.system.database")}</span>
              </div>

              {/* WireGuard */}
              <div className={cn(
                "flex flex-col items-center gap-1.5 md:gap-2 p-3 md:p-4 rounded-xl",
                wgUp ? "bg-success/10" : "bg-danger/10"
              )}>
                <div className={cn("w-2.5 h-2.5 md:w-3 md:h-3 rounded-full", wgUp ? "bg-success animate-pulse" : "bg-danger")} />
                <span className={cn("text-base md:text-lg font-bold", wgUp ? "text-success" : "text-danger")}>
                  {wgUp ? t("settings.system.up") : t("settings.system.down")}
                </span>
                <span className="text-[10px] md:text-xs text-on-surface-variant">WireGuard</span>
              </div>

              {/* Tunnels */}
              <div className="flex flex-col items-center gap-1.5 md:gap-2 p-3 md:p-4 rounded-xl bg-primary/10">
                <span className="text-xl md:text-2xl font-bold text-primary">{health?.tunnel_count ?? 0}</span>
                <span className="text-[10px] md:text-xs text-on-surface-variant">{t("settings.system.tunnels")}</span>
              </div>

              {/* Uptime */}
              <div className="flex flex-col items-center gap-1.5 md:gap-2 p-3 md:p-4 rounded-xl bg-on-surface-variant/10">
                <span className="text-base md:text-lg font-bold text-on-surface-variant">
                  {health?.uptime_seconds ? formatUptime(health.uptime_seconds) : "—"}
                </span>
                <span className="text-[10px] md:text-xs text-on-surface-variant">{t("settings.system.uptime")}</span>
              </div>
            </div>
          </div>

          {/* Resource cards - 3 equal columns */}
          <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
            {/* CPU card */}
            <div className="bg-surface-1 rounded-xl p-5 md:p-7 flex items-center justify-between border border-outline-variant/10 hover:bg-surface-2 transition-colors">
              <div className="space-y-0 min-w-0">
                <span className="text-[10px] font-bold uppercase tracking-widest text-on-surface-variant">
                  {t("settings.system.cpu")}
                </span>
                <div className="flex items-baseline gap-2 mt-1">
                  <span className="text-3xl md:text-4xl font-extrabold text-on-surface-variant tracking-tighter">
                    {metrics ? `${metrics.cpu_percent}%` : "—"}
                  </span>
                  <span className="text-xs md:text-sm text-on-surface-variant font-medium">
                    {metrics ? t("settings.system.cores", { count: metrics.cpu_count }) : ""}
                  </span>
                </div>
                <Sparkline data={cpuHistory} colorClass="bg-on-surface-variant" />
              </div>
              <DonutGauge
                percent={metrics?.cpu_percent ?? 0}
                colorClass="text-on-surface-variant"
                icon={Cpu}
              />
            </div>

            {/* RAM card */}
            <div className="bg-surface-1 rounded-xl p-5 md:p-7 flex items-center justify-between border border-outline-variant/10 hover:bg-surface-2 transition-colors">
              <div className="space-y-0 min-w-0">
                <span className="text-[10px] font-bold uppercase tracking-widest text-on-surface-variant">
                  {t("settings.system.ram")}
                </span>
                <div className="flex items-baseline gap-2 mt-1">
                  <span className="text-3xl md:text-4xl font-extrabold text-primary tracking-tighter">
                    {metrics ? `${metrics.ram_percent}%` : "—"}
                  </span>
                  <span className="text-xs md:text-sm text-on-surface-variant font-medium">
                    {metrics ? `/ ${metrics.ram_total_gb} GB` : ""}
                  </span>
                </div>
                <Sparkline data={ramHistory} colorClass="bg-primary" />
              </div>
              <DonutGauge percent={metrics?.ram_percent ?? 0} colorClass="text-primary" icon={MemoryStick} />
            </div>

            {/* Disk card */}
            <div className="bg-surface-1 rounded-xl p-5 md:p-7 flex items-center justify-between border border-outline-variant/10 hover:bg-surface-2 transition-colors">
              <div className="space-y-0 min-w-0">
                <span className="text-[10px] font-bold uppercase tracking-widest text-on-surface-variant">
                  {t("settings.system.disk")}
                </span>
                <div className="flex items-baseline gap-2 mt-1">
                  <span className="text-3xl md:text-4xl font-extrabold text-success tracking-tighter">
                    {metrics ? `${metrics.disk_percent}%` : "—"}
                  </span>
                  <span className="text-xs md:text-sm text-on-surface-variant font-medium">
                    {metrics ? `/ ${metrics.disk_total_gb} GB` : ""}
                  </span>
                </div>
                <Sparkline data={diskHistory} colorClass="bg-success" />
              </div>
              <DonutGauge
                percent={metrics?.disk_percent ?? 0}
                colorClass="text-success"
                icon={HardDrive}
              />
            </div>
          </div>
        </section>
      )}

      {activeTab === "general" && (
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

          {/* Backup & Restore - full width */}
          <section className="bg-surface-1 rounded-xl p-8 border border-outline-variant/10">
            <header className="mb-6">
              <h3 className="text-xl font-bold text-on-surface flex items-center gap-2">
                <CloudUpload className="text-primary " aria-hidden />
                {t("settings.backup.title")}
              </h3>
            </header>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-8">
              {/* Descargar respaldo */}
              <div className="text-center">
                <div className="bg-surface-2 rounded-xl p-6 mb-4">
                  <Download className="size-9 text-primary " aria-hidden />
                </div>
                <h4 className="font-bold text-on-surface mb-2">{t("settings.backup.downloadTitle")}</h4>
                <p className="text-sm text-on-surface-variant mb-4">{t("settings.backup.downloadDesc")}</p>
                <Button onClick={() => setBackupDialog(true)} variant="outline">
                  {t("settings.backup.download")}
                </Button>
              </div>

              {/* Restaurar copia */}
              <div className="text-center">
                <div className="bg-surface-2 rounded-xl p-6 mb-4">
                  <Upload className="size-9 text-success " aria-hidden />
                </div>
                <h4 className="font-bold text-on-surface mb-2">{t("settings.backup.restoreTitle")}</h4>
                <p className="text-sm text-on-surface-variant mb-4">{t("settings.backup.restoreDesc")}</p>
                <label className="inline-flex items-center gap-2 px-4 py-2 bg-success text-on-success text-sm font-bold rounded-full cursor-pointer hover:opacity-90 transition-opacity">
                  <span>{t("settings.backup.chooseFile")}</span>
                  <input
                    id="restore-file"
                    type="file"
                    accept=".db"
                    className="hidden"
                    onChange={(e) => {
                      const file = e.target.files?.[0];
                      if (file) setRestoreFile(file);
                    }}
                  />
                </label>
                {restoreFile && (
                  <Button
                    onClick={() => setRestoreDialog(true)}
                    variant="outline"
                    className="ml-2"
                  >{t("settings.backup.restore")}</Button>
                )}
                <p className="text-[11px] text-on-surface-variant text-center mt-2">
                  {t("settings.backup.restoreHint")}
                </p>
              </div>
            </div>

            {/* Reiniciar WG */}
            <div className="mt-8 pt-6 border-t border-outline-variant/20">
              <div className="flex items-center justify-between p-4 bg-success/10 rounded-xl">
                <div className="flex items-center gap-3">
                  <TriangleAlert className="text-success " aria-hidden />
                  <div>
                    <p className="text-xs font-bold text-success uppercase tracking-wide">{t("settings.wg.advanced")}</p>
                    <p className="text-[10px] text-success/80 leading-tight">{t("settings.wg.advancedDesc")}</p>
                  </div>
                </div>
                <button
                  onClick={() => setRebootDialog(true)}
                  disabled={wgRestart.isPending}
                  className="px-4 py-2 bg-success text-on-success text-xs font-bold rounded-full hover:opacity-90 transition-opacity disabled:opacity-60"
                >
                  {wgRestart.isPending ? "…" : t("settings.wg.restart")}
                </button>
              </div>
              {wgRestart.isSuccess && (
                <p className="text-xs text-on-surface-variant font-medium text-center mt-2">{t("settings.wg.restarted")}</p>
              )}
            </div>
          </section>

          {/* Reiniciar bienvenida */}
          <section className="bg-surface-1 rounded-xl p-8 border border-outline-variant/10">
            <header className="mb-6">
              <h3 className="text-xl font-bold text-on-surface flex items-center gap-2">
                <RefreshCw className="text-primary " aria-hidden />
                {t("settings.onboarding.title")}
              </h3>
            </header>
            <p className="text-sm text-on-surface-variant mb-4">
              {t("settings.onboarding.desc")}
            </p>
            <Button
              variant="outline"
              onClick={() => setResetOnboardingOpen(true)}
            >
              {t("settings.onboarding.button")}
            </Button>
            <ConfirmDialog
              open={resetOnboardingOpen}
              onOpenChange={setResetOnboardingOpen}
              title={t("settings.onboarding.confirmTitle")}
              description={t("settings.onboarding.confirmDesc")}
              confirmLabel={t("settings.onboarding.confirm")}
              danger
              onConfirm={() => {
                systemApi
                  .resetOnboarding()
                  .then(() => window.location.reload())
                  .catch(() => toast({ tone: "error", title: t("settings.onboarding.error") }));
              }}
            />
          </section>
        </div>
      )}

      {activeTab === "test" && (
        <SpeedTestTab />
      )}

      {activeTab === "ad" && (
        <ADConfigurationTab />
      )}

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
        open={rebootDialog}
        onOpenChange={setRebootDialog}
        title={t("settings.wg.restartTitle")}
        description={t("settings.wg.restartDesc")}
        onConfirm={() => wgRestart.mutate()}
        confirmLabel={t("settings.wg.restartConfirm")}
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

      <ConfirmDialog
        open={backupDialog}
        onOpenChange={setBackupDialog}
        title={t("settings.backup.download")}
        description={t("settings.backup.downloadDialogDesc")}
        onConfirm={() => {
          setBackupDialog(false);
          systemApi.exportBackup();
        }}
        confirmLabel={t("settings.backup.downloadConfirm")}
      />

      <ConfirmDialog
        open={restoreDialog}
        onOpenChange={(v) => {
          setRestoreDialog(v);
          if (!v) setRestoreFile(null);
        }}
        title={t("settings.backup.restoreTitle")}
        description={
          <>
            <span className="text-danger font-bold">{t("settings.backup.restoreWarning")}</span> {t("settings.backup.restoreBody")}
            <br /><br />
            {t("settings.backup.chosenFile")} <code className="font-mono">{restoreFile?.name}</code>
          </>
        }
        onConfirm={() => {
          if (restoreFile) restoreBackup.mutate(restoreFile);
        }}
        confirmLabel={t("settings.backup.restore")}
        danger
      />
    </div>
  );
}
