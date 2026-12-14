import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Globe, KeyRound, Plus, ShieldCheck, ShieldOff, Trash2, UserCheck, UserX, X } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { MoveOrgButton } from "@/components/org/MoveOrgButton";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Checkbox } from "@/components/ui/checkbox";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { usersApi, type UserDetail } from "@/api/users";
import { useAuth } from "@/contexts/AuthContext";
import { ROLES, roleOf } from "@/lib/roles";
import { cn } from "@/lib/utils";
import type { Role } from "@/types/auth";
import { formatDate } from "./format";

export type UserDetailTab = "resumen" | "cuenta" | "accesos";
export type UserDetailAction = "reset" | "toggle" | "groups" | "assignNetwork" | "resetMfa";

interface Props {
  user: UserDetail;
  tab: UserDetailTab;
  onTabChange: (t: UserDetailTab) => void;
  /** Dialogs and confirmations live on the page, like in Equipos. */
  onAction: (user: UserDetail, action: UserDetailAction) => void;
  embedded?: boolean;
}

function Tile({ label, value, tone }: { label: string; value: string; tone?: string }) {
  return (
    <div className="rounded-m3-md bg-surface p-3">
      <div className="text-[11px] font-bold text-muted-fg">{label}</div>
      <div className={cn("mt-1 truncate text-sm font-extrabold", tone ?? "text-on-surface")}>{value}</div>
    </div>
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

export function UserPanel({ user, tab, onTabChange, onAction, embedded }: Props) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [email, setEmail] = useState(user.email ?? "");
  const [isAdmin, setIsAdmin] = useState(user.is_admin);
  const [role, setRole] = useState<Role>(roleOf(user));
  // Only a full administrator changes roles or someone else's second factor.
  const canManage = roleOf(useAuth().user) === "admin";
  const [saveError, setSaveError] = useState("");
  const isRoot = user.username === "admin";

  const networks = useQuery({
    queryKey: ["user-networks", user.id],
    queryFn: () => usersApi.getNetworks(user.id).then((r) => r.data),
  });

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["users"] });
    qc.invalidateQueries({ queryKey: ["user-groups"] });
    qc.invalidateQueries({ queryKey: ["user-networks"] });
  };

  const save = useMutation({
    mutationFn: () =>
      usersApi.update(user.id, {
        email: email.trim() || undefined,
        is_admin: isAdmin,
        ...(canManage && isAdmin && role !== roleOf(user) ? { role } : {}),
      }),
    onSuccess: () => {
      setSaveError("");
      refresh();
    },
    onError: (err: unknown) => {
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setSaveError(detail ?? t("people.errors.save"));
    },
  });

  const removeGroup = useMutation({
    mutationFn: (groupId: number) => usersApi.removeGroup(user.id, groupId),
    onSuccess: refresh,
  });

  const removeNetwork = useMutation({
    mutationFn: (networkId: number) => usersApi.removeNetwork(user.id, networkId),
    onSuccess: refresh,
  });

  return (
    <section
      aria-label={t("people.detail.label", { name: user.username })}
      className={cn("flex flex-col gap-4", !embedded && "rounded-m3-xl border border-outline-variant bg-surface-1 p-5")}
    >
      {/* ── Hero ─────────────────────────────────────────────────────────── */}
      <div className="flex items-start gap-3">
        <span
          className={cn(
            "flex size-12 shrink-0 items-center justify-center rounded-full text-lg font-extrabold",
            user.is_active ? "bg-primary/15 text-primary" : "bg-surface-2 text-on-surface-variant",
          )}
        >
          {user.username.slice(0, 1).toUpperCase()}
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="truncate text-[22px] font-extrabold text-on-surface">{user.username}</h2>
            <span
              className={cn(
                "rounded-full px-2.5 py-0.5 text-[11px] font-bold",
                user.is_active ? "bg-success/15 text-success" : "bg-warning/15 text-warning",
              )}
            >
              {user.is_active ? t("people.active") : t("people.disabled")}
            </span>
            {user.is_admin && (
              <span className="inline-flex items-center gap-1 rounded-full bg-secondary-container px-2.5 py-0.5 text-[11px] font-bold text-on-secondary-container">
                <ShieldCheck className="size-3" aria-hidden />
                {roleOf(user) === "admin" ? t("people.admin") : t(`security.roles.${roleOf(user)}`)}
              </span>
            )}
            {user.totp_enabled && (
              <span className="rounded-full bg-success/15 px-2.5 py-0.5 text-[11px] font-bold text-success">
                {t("security.users.mfaActive")}
              </span>
            )}
            {user.must_change_password && (
              <span className="rounded-full border border-outline-variant px-2.5 py-0.5 text-[11px] font-bold text-on-surface-variant">
                {t("people.detail.tempPassword")}
              </span>
            )}
          </div>
          <p className="mt-1 truncate text-[13px] text-on-surface-variant">
            {user.email || t("people.noEmail")} · {t("people.detail.created", { date: formatDate(user.created_at) })}
          </p>
        </div>
      </div>

      {/* ── Tabs ─────────────────────────────────────────────────────────── */}
      <Tabs value={tab} onValueChange={(v) => onTabChange(v as UserDetailTab)}>
        <TabsList className="w-full justify-start">
          <TabsTrigger value="resumen">{t("people.detail.tabs.summary")}</TabsTrigger>
          <TabsTrigger value="cuenta">{t("people.detail.tabs.account")}</TabsTrigger>
          <TabsTrigger value="accesos">{t("people.detail.tabs.access")}</TabsTrigger>
        </TabsList>

        {/* Resumen */}
        <TabsContent value="resumen" className="space-y-4">
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <Tile label={t("people.detail.lastLogin")} value={formatDate(user.last_login_at)} />
            <Tile
              label={t("people.detail.failedLogins")}
              value={String(user.failed_login_count)}
              tone={user.failed_login_count > 0 ? "text-warning" : "text-on-surface"}
            />
            <Tile label={t("people.detail.source")} value={user.auth_source === "ad" ? t("people.detail.sourceAd") : t("people.detail.sourceLocal")} />
            <Tile label={t("people.detail.password")} value={user.must_change_password ? t("people.detail.passwordTemporary") : t("people.detail.passwordSet")} />
          </div>

          <div>
            <h3 className="text-sm font-bold text-on-surface">{t("people.detail.accessGroups")}</h3>
            <p className="mt-0.5 mb-2 text-xs text-muted-fg">
              {t("people.detail.accessGroupsHint")}
            </p>
            <div className="flex flex-wrap gap-1.5">
              {user.groups.length === 0 ? (
                <span className="text-xs text-muted-fg">{t("people.detail.noGroupsNoAccess")}</span>
              ) : (
                user.groups.map((g) => (
                  <span key={g.id} className="rounded-full bg-secondary-container px-2.5 py-1 text-xs font-semibold text-on-secondary-container">
                    {g.name}
                  </span>
                ))
              )}
            </div>
          </div>

          <div>
            <h3 className="text-sm font-bold text-on-surface">{t("people.detail.directNetworks")}</h3>
            <p className="mt-0.5 mb-2 text-xs text-muted-fg">
              {t("people.detail.directNetworksHint")}
            </p>
            {networks.isLoading ? (
              <p className="text-sm text-muted-fg">{t("people.detail.calculating")}</p>
            ) : (networks.data ?? []).length === 0 ? (
              <p className="rounded-m3-md bg-surface-2 p-3 text-sm text-on-surface-variant">
                {t("people.detail.directNetworksNone")}
              </p>
            ) : (
              <ul className="flex flex-col gap-1.5">
                {(networks.data ?? []).map((a) => (
                  <li key={a.id} className="flex items-center justify-between gap-2 rounded-m3-md bg-surface-2 px-3 py-2.5 text-[13px]">
                    <span className="flex items-center gap-2">
                      <span className={cn("size-2.5 rounded-full", a.action === "allow" ? "bg-success" : "bg-danger")} aria-hidden />
                      <strong className="font-semibold text-on-surface">{a.network_name}</strong>
                      <code className="font-mono text-xs text-on-surface-variant">{a.subnet}</code>
                    </span>
                    <span className="text-xs text-on-surface-variant">{a.action === "allow" ? t("people.allow") : t("people.deny")}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </TabsContent>

        {/* Cuenta */}
        <TabsContent value="cuenta" className="space-y-3">
          <Section title={t("people.detail.accountData")}>
            <div className="space-y-3">
              <div>
                <Label htmlFor="user-email" className="text-xs">{t("people.detail.email")}</Label>
                <Input
                  id="user-email"
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder={t("people.detail.emailPlaceholder")}
                  className="mt-1"
                />
              </div>
              <div className="flex items-center gap-2">
                <Checkbox
                  id="user-admin"
                  checked={isAdmin}
                  onCheckedChange={(v) => setIsAdmin(v === true)}
                  disabled={isRoot}
                />
                <Label htmlFor="user-admin" className={cn("text-sm", isRoot && "opacity-50")}>
                  {t("people.detail.adminCheckbox")}
                </Label>
              </div>
              {isAdmin && (
                <div className="space-y-1.5">
                  <Label htmlFor="user-role" className="text-xs">{t("security.roles.label")}</Label>
                  {canManage ? (
                    <select
                      id="user-role"
                      value={role}
                      onChange={(e) => setRole(e.target.value as Role)}
                      aria-describedby="user-role-help"
                      className="flex min-h-11 w-full rounded-md border border-outline-variant bg-surface-dim px-3 text-sm text-on-surface focus-visible:outline-hidden focus-visible:ring-1 focus-visible:ring-primary"
                    >
                      {ROLES.map((r) => (
                        <option key={r} value={r}>{t(`security.roles.${r}`)}</option>
                      ))}
                    </select>
                  ) : (
                    <p className="text-sm font-semibold text-on-surface">{t(`security.roles.${role}`)}</p>
                  )}
                  <ul id="user-role-help" className="space-y-0.5 text-xs text-muted-fg">
                    {ROLES.map((r) => (
                      <li key={r} className={cn(r === role && "font-semibold text-on-surface")}>
                        {t(`security.roles.${r}`)}: {t(`security.roles.${r}Hint`)}
                      </li>
                    ))}
                  </ul>
                  {!canManage && <p className="text-xs text-muted-fg">{t("security.roles.onlyAdmin")}</p>}
                </div>
              )}
              {saveError && <p role="alert" className="text-sm text-danger">{saveError}</p>}
              <div className="flex justify-end">
                <Button
                  onClick={() => save.mutate()}
                  disabled={save.isPending}
                  className="rounded-full"
                >
                  {save.isPending ? t("people.detail.saving") : t("people.detail.save")}
                </Button>
              </div>
            </div>
          </Section>

          <Section
            title={t("people.detail.accountStatus")}
            hint={t("people.detail.accountStatusHint")}
          >
            <div className="flex flex-wrap gap-2">
              <Button
                variant={user.is_active ? "destructive" : "outline"}
                disabled={isRoot}
                onClick={() => onAction(user, "toggle")}
                className="rounded-full"
              >
                {user.is_active ? <UserX className="mr-2 size-4" aria-hidden /> : <UserCheck className="mr-2 size-4" aria-hidden />}
                {user.is_active ? t("people.detail.deactivateAccount") : t("people.detail.activateAccount")}
              </Button>
              <Button variant="outline" onClick={() => onAction(user, "reset")} className="rounded-full">
                <KeyRound className="mr-2 size-4" aria-hidden />
                {t("people.detail.resetPassword")}
              </Button>
              {user.totp_enabled && canManage && (
                <Button variant="outline" onClick={() => onAction(user, "resetMfa")} className="rounded-full">
                  <ShieldOff className="mr-2 size-4" aria-hidden />
                  {t("security.users.resetMfa")}
                </Button>
              )}
              <MoveOrgButton kind="user" id={user.id} name={user.username} orgId={user.org_id} />
            </div>
            {isRoot && (
              <p className="mt-2 text-xs text-muted-fg">{t("people.detail.rootCannotDisable")}</p>
            )}
          </Section>
        </TabsContent>

        {/* Accesos */}
        <TabsContent value="accesos" className="space-y-3">
          <Section title={t("people.detail.groups")} hint={t("people.detail.groupsHint")}>
            <div className="mb-3 flex flex-wrap gap-1.5">
              {user.groups.length === 0 ? (
                <span className="text-xs text-muted-fg">{t("people.detail.noGroupsYet")}</span>
              ) : (
                user.groups.map((g) => (
                  <span key={g.id} className="inline-flex items-center gap-1.5 rounded-full bg-secondary-container px-2.5 py-1 text-xs font-semibold text-on-secondary-container">
                    {g.name}
                    <button
                      type="button"
                      aria-label={t("people.detail.remove", { name: g.name })}
                      onClick={() => removeGroup.mutate(g.id)}
                      disabled={removeGroup.isPending}
                      className="rounded-full p-0.5 hover:bg-black/10 disabled:opacity-50"
                    >
                      <X className="size-3" aria-hidden />
                    </button>
                  </span>
                ))
              )}
            </div>
            <Button variant="outline" size="sm" onClick={() => onAction(user, "groups")} className="rounded-full">
              <Plus className="mr-1.5 size-4" aria-hidden />
              {t("people.detail.manageGroups")}
            </Button>
          </Section>

          <Section
            title={t("people.detail.assignedNetworks")}
            hint={t("people.detail.assignedNetworksHint")}
          >
            {networks.isLoading ? (
              <p className="text-sm text-muted-fg">{t("people.detail.calculating")}</p>
            ) : (networks.data ?? []).length === 0 ? (
              <p className="mb-3 text-sm text-on-surface-variant">
                {t("people.detail.assignedNetworksNone")}
              </p>
            ) : (
              <ul className="mb-3 flex flex-col gap-1.5">
                {(networks.data ?? []).map((a) => (
                  <li key={a.id} className="flex items-center gap-2 rounded-m3-md bg-surface-2 px-3 py-2.5 text-[13px]">
                    <Globe className="size-4 shrink-0 text-on-surface-variant" aria-hidden />
                    <strong className="font-semibold text-on-surface">{a.network_name}</strong>
                    <code className="font-mono text-xs text-on-surface-variant">{a.subnet}</code>
                    <Badge variant={a.action === "allow" ? "default" : "destructive"} className="ml-auto text-[10px]">
                      {a.action === "allow" ? t("people.allow") : t("people.deny")}
                    </Badge>
                    <button
                      type="button"
                      aria-label={t("people.detail.remove", { name: a.network_name })}
                      onClick={() => removeNetwork.mutate(a.network_id)}
                      disabled={removeNetwork.isPending}
                      className="rounded-full p-1 text-on-surface-variant hover:bg-danger/10 hover:text-danger disabled:opacity-50"
                    >
                      <Trash2 className="size-3.5" aria-hidden />
                    </button>
                  </li>
                ))}
              </ul>
            )}
            <Button variant="outline" size="sm" onClick={() => onAction(user, "assignNetwork")} className="rounded-full">
              <Plus className="mr-1.5 size-4" aria-hidden />
              {t("people.assignNetwork")}
            </Button>
          </Section>
        </TabsContent>
      </Tabs>
    </section>
  );
}
