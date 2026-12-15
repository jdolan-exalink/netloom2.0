import { useState, useEffect } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { DirectorySync } from "./DirectorySync";
import { useForm } from "react-hook-form";
import { Trans, useTranslation } from "react-i18next";
import { systemApi, type ADConfigUpdate, type ADGroupMapping, type ADGroupMappingCreate } from "@/api/system";
import { groupsApi } from "@/api/networks";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { FolderSync, Link, Plus, RefreshCw, Search, Trash2, Users } from "lucide-react";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { ConfirmDialog } from "./shared";
import { DEFAULT_ORG_ID } from "@/api/organizations";
import { errorDetail } from "@/lib/roles";
import { useOrganizations } from "@/lib/useOrganizations";

// ─── AD Configuration Tab ───────────────────────────────────────────────────────

function ADConfiguration() {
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

  // Several organizations: each mapping says which one its people land in (none: Default).
  const { orgs, multi: multiOrg } = useOrganizations();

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
  const [mappingOrgId, setMappingOrgId] = useState<number | null>(null);
  const mappingGroups = multiOrg
    ? netloomGroups.filter((g) => (g.org_id ?? DEFAULT_ORG_ID) === (mappingOrgId ?? DEFAULT_ORG_ID))
    : netloomGroups;

  const handleCreateMapping = () => {
    if (newMapping) {
      createMapping.mutate({ ...newMapping, org_id: multiOrg ? mappingOrgId : null }, {
        onSuccess: () => {
          setShowMappingForm(false);
          setNewMapping(null);
          setMappingOrgId(null);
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
                        {multiOrg && (
                          <div className="mt-1 text-xs text-on-surface-variant">
                            {t("settings.ad.mapping.orgLabel", { name: m.org_name ?? t("settings.ad.mapping.orgDefault") })}
                          </div>
                        )}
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

            {multiOrg && (
              <div className="space-y-2">
                <label htmlFor="ad-mapping-org" className="text-sm font-medium">{t("settings.ad.mapping.colOrg")}</label>
                <p className="text-xs text-on-surface-variant">{t("settings.ad.mapping.orgHint")}</p>
                <select
                  id="ad-mapping-org"
                  className="w-full h-10 px-3 rounded-lg border border-outline-variant bg-surface-dim focus-visible:ring-2 focus-visible:ring-primary text-sm"
                  value={mappingOrgId ?? ""}
                  onChange={(e) => {
                    setMappingOrgId(e.target.value ? Number(e.target.value) : null);
                    setNewMapping((prev) => (prev ? { ...prev, netloom_group_id: 0 } : prev));
                  }}
                >
                  <option value="">{t("settings.ad.mapping.orgDefault")}</option>
                  {orgs.filter((o) => o.id !== DEFAULT_ORG_ID).map((o) => (
                    <option key={o.id} value={o.id}>{o.name}</option>
                  ))}
                </select>
              </div>
            )}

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
                    {mappingGroups.map((g) => (
                      <SelectItem key={g.id} value={g.id.toString()}>{g.name}</SelectItem>
                    ))}
                    <SelectItem value="__new__">{t("settings.ad.mapping.createGroupOption")}</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </div>
          </div>

          {createMapping.isError && (
            <p role="alert" className="text-sm text-danger">
              {errorDetail(createMapping.error) ?? t("settings.ad.mapping.saveError")}
            </p>
          )}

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

export function AdPage() {
  return (
    <div className="pb-16 space-y-6">
      <ADConfiguration />
      <DirectorySync />
    </div>
  );
}
