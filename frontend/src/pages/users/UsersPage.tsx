import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { QueryState } from "@/components/ui/page-state";
import { Loader2, Mail, Plus, Shield, ShieldAlert } from "lucide-react";
import { usersApi, groupsApi, type UserDetail } from "@/api/users";
import { networksApi } from "@/api/networks";
import { authApi } from "@/api/auth";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Checkbox } from "@/components/ui/checkbox";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { ConfirmDialog } from "@/pages/devices/ConfirmDialog";
import { UserPanel, type UserDetailAction, type UserDetailTab } from "./UserDetail";
import { UsersFilters, filterUsers, type UserFilter } from "./UsersFilters";
import { UsersStats } from "./UsersStats";
import { UsersTable, type UserRowAction } from "./UsersTable";
import { useOrganizations } from "@/lib/useOrganizations";
import { getActiveOrg, roleOf } from "@/lib/roles";
import { useAuth } from "@/contexts/AuthContext";
import { InviteDialog } from "./InviteDialog";
import { InvitationsSection } from "./InvitationsSection";

const makeUserSchema = (t: TFunction) => z.object({
  username: z.string().min(3, t("people.validation.min3")).max(50),
  email: z.string().email(t("people.validation.invalidEmail")).or(z.literal("")).optional(),
  password: z.string().min(8, t("people.validation.min8")).max(128),
  password_confirm: z.string().min(8, t("people.validation.min8")).max(128),
  is_active: z.boolean().default(true),
  is_admin: z.boolean().default(false),
}).refine((data) => data.password === data.password_confirm, {
  message: t("people.validation.passwordMismatch"),
  path: ["password_confirm"],
});
type UserFormData = z.infer<ReturnType<typeof makeUserSchema>>;

const makeResetPasswordSchema = (t: TFunction) => z.object({
  new_password: z.string().min(8, t("people.validation.min8")).max(128),
  new_password_confirm: z.string().min(8, t("people.validation.min8")).max(128),
}).refine((data) => data.new_password === data.new_password_confirm, {
  message: t("people.validation.passwordMismatch"),
  path: ["new_password_confirm"],
});
type ResetPasswordFormData = z.infer<ReturnType<typeof makeResetPasswordSchema>>;

export function UsersPage() {
  const { t } = useTranslation();
  const userSchema = useMemo(() => makeUserSchema(t), [t]);
  const resetPasswordSchema = useMemo(() => makeResetPasswordSchema(t), [t]);
  const qc = useQueryClient();
  // Organizations: only a superadmin with more than one sees the org column and picker.
  const { orgs, multi: multiOrg } = useOrganizations();
  const [newOrgId, setNewOrgId] = useState<number>(() => getActiveOrg() ?? 1);
  // `?q=` comes from the Ctrl K palette.
  const [search, setSearch] = useState(() => new URLSearchParams(window.location.search).get("q") ?? "");
  const [filter, setFilter] = useState<UserFilter>("all");
  const [selected, setSelected] = useState<UserDetail | null>(null);
  const [detailTab, setDetailTab] = useState<UserDetailTab>("resumen");
  const [showCreateDialog, setShowCreateDialog] = useState(false);
  const [showInviteDialog, setShowInviteDialog] = useState(false);
  const { user: me } = useAuth();
  const canManage = roleOf(me) === "admin";
  const [resettingUser, setResettingUser] = useState<UserDetail | null>(null);
  const [managingGroupsUser, setManagingGroupsUser] = useState<UserDetail | null>(null);
  const [managingNetworksUser, setManagingNetworksUser] = useState<UserDetail | null>(null);
  const [assignNetworkUserId, setAssignNetworkUserId] = useState<number | null>(null);
  const [assignNetworkId, setAssignNetworkId] = useState<string>("");
  const [assignNetworkAction, setAssignNetworkAction] = useState<"allow" | "deny">("allow");
  const [assignNetworkError, setAssignNetworkError] = useState("");
  const [confirmToggle, setConfirmToggle] = useState<UserDetail | null>(null);
  const [confirmResetMfa, setConfirmResetMfa] = useState<UserDetail | null>(null);
  const [actionError, setActionError] = useState("");

  // ── Queries ──────────────────────────────────────────────────────────────
  const usersQuery = useQuery({
    queryKey: ["users"],
    queryFn: () => usersApi.list().then((r) => r.data),
  });
  const users = usersQuery.data ?? [];

  const { data: groups = [] } = useQuery({
    queryKey: ["groups"],
    queryFn: () => groupsApi.list().then((r) => r.data),
  });

  const { data: userGroups = [] } = useQuery({
    queryKey: ["user-groups", managingGroupsUser?.id],
    queryFn: () => managingGroupsUser ? usersApi.getGroups(managingGroupsUser.id).then((r) => r.data) : Promise.resolve([]),
    enabled: !!managingGroupsUser,
  });

  const { data: userNetworks = [] } = useQuery({
    queryKey: ["user-networks", managingNetworksUser?.id],
    queryFn: () => managingNetworksUser ? usersApi.getNetworks(managingNetworksUser.id).then((r) => r.data) : Promise.resolve([]),
    enabled: !!managingNetworksUser,
  });

  const { data: allNetworks = [] } = useQuery({
    queryKey: ["networks"],
    queryFn: () => networksApi.list().then((r) => r.data),
  });

  // ── Mutations ────────────────────────────────────────────────────────────
  const createUserMutation = useMutation({
    mutationFn: (data: Parameters<typeof usersApi.create>[0]) => usersApi.create(data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["users"] });
      setShowCreateDialog(false);
      createForm.reset();
    },
  });

  const disableUserMutation = useMutation({
    mutationFn: (id: number) => usersApi.disable(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["users"] });
      qc.invalidateQueries({ queryKey: ["peers"] });
      setConfirmToggle(null);
    },
    onError: (err: unknown) => setActionError(detailOf(err, t("people.errors.disable"))),
  });

  const enableUserMutation = useMutation({
    mutationFn: (id: number) => usersApi.enable(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["users"] });
      qc.invalidateQueries({ queryKey: ["peers"] });
      setConfirmToggle(null);
    },
    onError: (err: unknown) => setActionError(detailOf(err, t("people.errors.enable"))),
  });

  const resetMfaMutation = useMutation({
    mutationFn: (id: number) => authApi.mfaReset(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["users"] });
      setConfirmResetMfa(null);
    },
    onError: (err: unknown) => {
      setConfirmResetMfa(null);
      setActionError(detailOf(err, t("security.users.resetError")));
    },
  });

  const resetPasswordMutation = useMutation({
    mutationFn: ({ id, password }: { id: number; password: string }) => usersApi.resetPassword(id, password),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["users"] });
      setResettingUser(null);
      resetForm.reset();
    },
  });

  const assignGroupsMutation = useMutation({
    mutationFn: ({ userId, groupIds }: { userId: number; groupIds: number[] }) =>
      usersApi.assignGroups(userId, groupIds),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["user-groups"] });
      qc.invalidateQueries({ queryKey: ["users"] });
      setManagingGroupsUser(null);
    },
  });

  const assignNetworkMutation = useMutation({
    mutationFn: ({ userId, data }: { userId: number; data: { network_id: number; action: string } }) =>
      usersApi.assignNetwork(userId, data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["user-networks"] });
      qc.invalidateQueries({ queryKey: ["users"] });
      setAssignNetworkUserId(null);
      setAssignNetworkId("");
      setAssignNetworkAction("allow");
      setAssignNetworkError("");
    },
    onError: (err: unknown) => setAssignNetworkError(detailOf(err, t("people.errors.assignNetwork"))),
  });

  // ── Forms ────────────────────────────────────────────────────────────────
  const createForm = useForm<UserFormData>({
    resolver: zodResolver(userSchema),
    defaultValues: { username: "", email: "", password: "", password_confirm: "", is_active: true, is_admin: false },
  });

  const resetForm = useForm<ResetPasswordFormData>({
    resolver: zodResolver(resetPasswordSchema),
    defaultValues: { new_password: "", new_password_confirm: "" },
  });

  // ── Derived ──────────────────────────────────────────────────────────────
  const shown = filterUsers(users, search, filter);
  const counts = {
    active: users.filter((u) => u.is_active).length,
    disabled: users.filter((u) => !u.is_active).length,
    admins: users.filter((u) => u.is_admin).length,
  };
  // Keep the open popup in sync with the refreshed list.
  const liveSelected = selected ? (users.find((u) => u.id === selected.id) ?? selected) : null;

  const openDetail = (user: UserDetail, tab: UserDetailTab = "resumen") => {
    setSelected(user);
    setDetailTab(tab);
  };

  const handleRowAction = (user: UserDetail, action: UserRowAction) => {
    switch (action) {
      case "open":
        openDetail(user, "resumen");
        return;
      case "edit":
        openDetail(user, "cuenta");
        return;
      case "reset":
        setResettingUser(user);
        return;
      case "groups":
        setManagingGroupsUser(user);
        return;
      case "networks":
        setManagingNetworksUser(user);
        return;
      case "toggle":
        setActionError("");
        setConfirmToggle(user);
        return;
    }
  };

  const handleDetailAction = (user: UserDetail, action: UserDetailAction) => {
    setActionError("");
    if (action === "toggle") setConfirmToggle(user);
    else if (action === "reset") setResettingUser(user);
    else if (action === "groups") setManagingGroupsUser(user);
    else if (action === "resetMfa") setConfirmResetMfa(user);
    else if (action === "assignNetwork") {
      setAssignNetworkUserId(user.id);
      setAssignNetworkId("");
      setAssignNetworkAction("allow");
      setAssignNetworkError("");
    }
  };

  const handleAssignGroups = (selectedGroupIds: number[]) => {
    if (managingGroupsUser) assignGroupsMutation.mutate({ userId: managingGroupsUser.id, groupIds: selectedGroupIds });
  };

  const closeToggle = () => {
    setConfirmToggle(null);
    setActionError("");
  };

  return (
    <div className="flex flex-col gap-5">
      {/* ── Header ─────────────────────────────────────────────────────────── */}
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-[26px] font-extrabold tracking-tight text-on-surface">{t("people.title")}</h1>
          <p className="mt-1.5 max-w-2xl text-sm text-on-surface-variant">
            {t("people.subtitle")}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {canManage && (
            <button
              type="button"
              onClick={() => setShowInviteDialog(true)}
              className="flex min-h-11 items-center gap-2 rounded-full border border-outline-variant px-5 text-sm font-extrabold text-on-surface hover:bg-surface-2"
            >
              <Mail className="size-4" aria-hidden />
              {t("invitations.invite")}
            </button>
          )}
          <button
            type="button"
            onClick={() => setShowCreateDialog(true)}
            className="flex min-h-11 items-center gap-2 rounded-full bg-primary px-5 text-sm font-extrabold text-on-primary"
          >
            <Plus className="size-4" aria-hidden />
            {t("people.create")}
          </button>
        </div>
      </header>

      <UsersStats users={users} filter={filter} onFilter={setFilter} />

      <UsersFilters counts={counts} query={search} onQuery={setSearch} filter={filter} onFilter={setFilter} />

      {/* ── List ───────────────────────────────────────────────────────────── */}
      <section className="min-w-0 overflow-hidden rounded-m3-xl border border-outline-variant bg-surface-1">
        <QueryState query={usersQuery}>
        {shown.length === 0 ? (
          <p className="px-6 py-12 text-center text-sm text-on-surface-variant">
            {users.length === 0 ? t("people.emptyNone") : t("people.emptyNoMatch")}
          </p>
        ) : (
          <UsersTable users={shown} showOrg={multiOrg} selectedId={liveSelected?.id ?? null} onSelect={(u) => openDetail(u)} onAction={handleRowAction} />
        )}
        </QueryState>
      </section>

      <InvitationsSection canManage={canManage} showOrg={multiOrg} />

      <InviteDialog
        open={showInviteDialog}
        onOpenChange={setShowInviteDialog}
        groups={groups}
        orgs={multiOrg ? orgs : undefined}
        defaultOrgId={newOrgId}
      />

      {/* ── Detail popup ───────────────────────────────────────────────────── */}
      {liveSelected && (
        <Dialog open onOpenChange={(v) => { if (!v) setSelected(null); }}>
          <DialogContent className="max-h-[90dvh] max-w-3xl overflow-y-auto" aria-describedby={undefined}>
            <DialogHeader>
              <DialogTitle className="sr-only">{liveSelected.username}</DialogTitle>
            </DialogHeader>
            <UserPanel
              embedded
              user={liveSelected}
              tab={detailTab}
              onTabChange={setDetailTab}
              onAction={handleDetailAction}
            />
          </DialogContent>
        </Dialog>
      )}

      {/* ── Create ─────────────────────────────────────────────────────────── */}
      <Dialog open={showCreateDialog} onOpenChange={setShowCreateDialog}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("people.create")}</DialogTitle>
            <DialogDescription>
              {t("people.createDialog.description")}
            </DialogDescription>
          </DialogHeader>
          <form
            onSubmit={createForm.handleSubmit((data) => createUserMutation.mutate(multiOrg ? { ...data, org_id: newOrgId } : data))}
            className="space-y-4"
          >
            {multiOrg && (
              <div>
                <Label htmlFor="new-org">{t("organizations.field")}</Label>
                <select
                  id="new-org"
                  value={newOrgId}
                  onChange={(e) => setNewOrgId(Number(e.target.value))}
                  className="mt-1 h-10 w-full rounded-m3-sm border border-outline-variant bg-surface px-3 text-sm text-on-surface"
                >
                  {orgs.map((o) => (
                    <option key={o.id} value={o.id}>{o.name}</option>
                  ))}
                </select>
              </div>
            )}
            <div>
              <Label htmlFor="new-username">{t("people.createDialog.username")}</Label>
              <Input id="new-username" {...createForm.register("username")} className="mt-1" />
              {createForm.formState.errors.username && (
                <p className="mt-1 text-xs text-danger">{createForm.formState.errors.username.message}</p>
              )}
            </div>
            <div>
              <Label htmlFor="new-email">{t("people.createDialog.emailOptional")}</Label>
              <Input id="new-email" type="email" {...createForm.register("email")} className="mt-1" />
              {createForm.formState.errors.email && (
                <p className="mt-1 text-xs text-danger">{createForm.formState.errors.email.message}</p>
              )}
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <Label htmlFor="new-password">{t("people.createDialog.password")}</Label>
                <Input id="new-password" type="password" {...createForm.register("password")} className="mt-1" />
                {createForm.formState.errors.password && (
                  <p className="mt-1 text-xs text-danger">{createForm.formState.errors.password.message}</p>
                )}
              </div>
              <div>
                <Label htmlFor="new-password-confirm">{t("people.createDialog.passwordConfirm")}</Label>
                <Input id="new-password-confirm" type="password" {...createForm.register("password_confirm")} className="mt-1" />
                {createForm.formState.errors.password_confirm && (
                  <p className="mt-1 text-xs text-danger">{createForm.formState.errors.password_confirm.message}</p>
                )}
              </div>
            </div>
            <div className="flex items-center gap-4">
              <div className="flex items-center gap-2">
                <Checkbox
                  id="is_active"
                  checked={createForm.watch("is_active")}
                  onCheckedChange={(checked: boolean) => createForm.setValue("is_active", checked)}
                />
                <Label htmlFor="is_active">{t("people.createDialog.activeCheckbox")}</Label>
              </div>
              <div className="flex items-center gap-2">
                <Checkbox
                  id="is_admin"
                  checked={createForm.watch("is_admin")}
                  onCheckedChange={(checked: boolean) => createForm.setValue("is_admin", checked)}
                />
                <Label htmlFor="is_admin">{t("people.admin")}</Label>
              </div>
            </div>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setShowCreateDialog(false)}>
                {t("common.cancel")}
              </Button>
              <Button type="submit" disabled={createUserMutation.isPending}>
                {createUserMutation.isPending && <Loader2 className="h-4 w-4 mr-2 animate-spin" aria-hidden />}
                {t("people.create")}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      {/* ── Deactivate / activate ──────────────────────────────────────────── */}
      <ConfirmDialog
        open={!!confirmToggle}
        danger={!!confirmToggle?.is_active}
        busy={disableUserMutation.isPending || enableUserMutation.isPending}
        title={t(confirmToggle?.is_active ? "people.toggle.titleDeactivate" : "people.toggle.titleActivate", { name: confirmToggle?.username ?? "" })}
        body={
          confirmToggle?.is_active
            ? t("people.toggle.bodyDeactivate")
            : t("people.toggle.bodyActivate")
        }
        action={confirmToggle?.is_active ? t("people.toggle.deactivate") : t("people.toggle.activate")}
        onConfirm={() => {
          if (!confirmToggle) return;
          if (confirmToggle.is_active) disableUserMutation.mutate(confirmToggle.id);
          else enableUserMutation.mutate(confirmToggle.id);
        }}
        onCancel={closeToggle}
      />
      <ConfirmDialog
        open={!!confirmResetMfa}
        danger
        busy={resetMfaMutation.isPending}
        title={t("security.users.resetTitle", { name: confirmResetMfa?.username ?? "" })}
        body={t("security.users.resetBody")}
        action={t("security.users.resetConfirm")}
        onConfirm={() => confirmResetMfa && resetMfaMutation.mutate(confirmResetMfa.id)}
        onCancel={() => setConfirmResetMfa(null)}
      />
      {actionError && (
        <div
          role="alert"
          className="fixed bottom-6 left-1/2 z-50 max-w-[90vw] -translate-x-1/2 rounded-full bg-danger px-5 py-2.5 text-sm font-bold text-surface-dim shadow-2xl"
        >
          {actionError}
        </div>
      )}

      {/* ── Reset password ─────────────────────────────────────────────────── */}
      <Dialog open={!!resettingUser} onOpenChange={(open) => !open && setResettingUser(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("people.reset.title", { name: resettingUser?.username })}</DialogTitle>
            <DialogDescription>{t("people.reset.description")}</DialogDescription>
          </DialogHeader>
          <form onSubmit={resetForm.handleSubmit((data) => {
            if (resettingUser) resetPasswordMutation.mutate({ id: resettingUser.id, password: data.new_password });
          })} className="space-y-4">
            <div>
              <Label htmlFor="reset-password">{t("people.reset.newPassword")}</Label>
              <Input id="reset-password" type="password" {...resetForm.register("new_password")} className="mt-1" />
              {resetForm.formState.errors.new_password && (
                <p className="mt-1 text-xs text-danger">{resetForm.formState.errors.new_password.message}</p>
              )}
            </div>
            <div>
              <Label htmlFor="reset-password-confirm">{t("people.reset.newPasswordConfirm")}</Label>
              <Input id="reset-password-confirm" type="password" {...resetForm.register("new_password_confirm")} className="mt-1" />
              {resetForm.formState.errors.new_password_confirm && (
                <p className="mt-1 text-xs text-danger">{resetForm.formState.errors.new_password_confirm.message}</p>
              )}
            </div>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setResettingUser(null)}>
                {t("common.cancel")}
              </Button>
              <Button type="submit" disabled={resetPasswordMutation.isPending}>
                {resetPasswordMutation.isPending && <Loader2 className="h-4 w-4 mr-2 animate-spin" aria-hidden />}
                {t("people.reset.submit")}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      {/* ── Manage groups ──────────────────────────────────────────────────── */}
      <Dialog open={!!managingGroupsUser} onOpenChange={(open) => !open && setManagingGroupsUser(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("people.groupsDialog.title", { name: managingGroupsUser?.username })}</DialogTitle>
            <DialogDescription>{t("people.groupsDialog.description")}</DialogDescription>
          </DialogHeader>
          {managingGroupsUser && (
            <div className="space-y-4">
              <div className="space-y-2">
                {groups.map((group) => {
                  const isSelected = userGroups.some((ug) => ug.id === group.id);
                  return (
                    <label key={group.id} className="flex min-h-11 cursor-pointer items-center gap-3 rounded-m3-md px-2 hover:bg-surface-2">
                      <Checkbox
                        id={`group-${group.id}`}
                        checked={isSelected}
                        onCheckedChange={(checked: boolean) => {
                          const currentIds = userGroups.map((ug) => ug.id);
                          handleAssignGroups(checked ? [...currentIds, group.id] : currentIds.filter((id) => id !== group.id));
                        }}
                      />
                      <span className="text-sm font-semibold text-on-surface">{group.name}</span>
                      {group.description && <span className="text-xs text-muted-fg">— {group.description}</span>}
                    </label>
                  );
                })}
                {groups.length === 0 && (
                  <p className="text-sm text-on-surface-variant">{t("people.groupsDialog.empty")}</p>
                )}
              </div>
              <DialogFooter>
                <Button onClick={() => setManagingGroupsUser(null)} disabled={assignGroupsMutation.isPending}>
                  {t("people.done")}
                </Button>
              </DialogFooter>
            </div>
          )}
        </DialogContent>
      </Dialog>

      {/* ── Manage networks ────────────────────────────────────────────────── */}
      <Dialog open={!!managingNetworksUser} onOpenChange={(open) => !open && setManagingNetworksUser(null)}>
        <DialogContent className="max-w-2xl">
          <DialogHeader>
            <DialogTitle>{t("people.networksDialog.title", { name: managingNetworksUser?.username })}</DialogTitle>
            <DialogDescription>
              {t("people.networksDialog.description")}
            </DialogDescription>
          </DialogHeader>
          {managingNetworksUser && (
            <div className="space-y-4">
              <div className="flex justify-end">
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    setAssignNetworkUserId(managingNetworksUser.id);
                    setAssignNetworkId("");
                    setAssignNetworkAction("allow");
                    setAssignNetworkError("");
                  }}
                >
                  <Plus className="h-3.5 w-3.5 mr-1" aria-hidden /> {t("people.assignNetwork")}
                </Button>
              </div>
              {userNetworks.length === 0 ? (
                <p className="text-sm italic text-on-surface-variant">
                  {t("people.networksDialog.empty")}
                </p>
              ) : (
                <div className="max-h-64 space-y-1 overflow-y-auto">
                  {userNetworks.map((a) => (
                    <div key={a.id} className="flex items-center gap-3 rounded-m3-md bg-surface-2/60 px-3 py-2 text-sm">
                      {a.action === "allow" ? (
                        <Shield className="h-4 w-4 shrink-0 text-success" aria-hidden />
                      ) : (
                        <ShieldAlert className="h-4 w-4 shrink-0 text-danger" aria-hidden />
                      )}
                      <span className="font-medium">{a.network_name}</span>
                      <code className="rounded bg-surface-2 px-1 font-mono text-xs text-on-surface-variant">{a.subnet}</code>
                      <Badge variant={a.action === "allow" ? "default" : "destructive"} className="text-[10px]">
                        {a.action === "allow" ? t("people.allow") : t("people.deny")}
                      </Badge>
                      <Badge variant="outline" className="text-[10px]">{a.network_type}</Badge>
                    </div>
                  ))}
                </div>
              )}
              <DialogFooter>
                <Button onClick={() => setManagingNetworksUser(null)}>{t("people.done")}</Button>
              </DialogFooter>
            </div>
          )}
        </DialogContent>
      </Dialog>

      {/* ── Assign network ─────────────────────────────────────────────────── */}
      <Dialog open={assignNetworkUserId !== null} onOpenChange={(open) => {
        if (!open) { setAssignNetworkUserId(null); setAssignNetworkId(""); setAssignNetworkAction("allow"); setAssignNetworkError(""); }
      }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("people.assignNetwork")}</DialogTitle>
            <DialogDescription>
              {t("people.assignDialog.description")}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3 py-2">
            <div className="space-y-1">
              <Label>{t("people.assignDialog.target")}</Label>
              <Select value={assignNetworkId} onValueChange={setAssignNetworkId}>
                <SelectTrigger>
                  <SelectValue placeholder={t("people.assignDialog.targetPlaceholder")} />
                </SelectTrigger>
                <SelectContent>
                  {allNetworks.map((n: { id: number; name: string; subnet: string; network_type: string }) => (
                    <SelectItem key={n.id} value={String(n.id)}>
                      <div className="flex items-center gap-2">
                        <span className="font-medium">{n.name}</span>
                        <code className="font-mono text-xs text-on-surface-variant">{n.subnet}</code>
                      </div>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <Label>{t("people.assignDialog.action")}</Label>
              <Select value={assignNetworkAction} onValueChange={(v) => setAssignNetworkAction(v as "allow" | "deny")}>
                <SelectTrigger>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="allow">
                    <div className="flex items-center gap-2">
                      <Shield className="h-3.5 w-3.5 text-success" aria-hidden />
                      <span>{t("people.assignDialog.allowAccess")}</span>
                    </div>
                  </SelectItem>
                  <SelectItem value="deny">
                    <div className="flex items-center gap-2">
                      <ShieldAlert className="h-3.5 w-3.5 text-danger" aria-hidden />
                      <span>{t("people.assignDialog.denyAccess")}</span>
                    </div>
                  </SelectItem>
                </SelectContent>
              </Select>
            </div>
            {assignNetworkError && <p className="text-xs text-danger">{assignNetworkError}</p>}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setAssignNetworkUserId(null)}>
              {t("common.cancel")}
            </Button>
            <Button
              onClick={() => {
                if (assignNetworkUserId && assignNetworkId) {
                  assignNetworkMutation.mutate({
                    userId: assignNetworkUserId,
                    data: { network_id: parseInt(assignNetworkId), action: assignNetworkAction },
                  });
                }
              }}
              disabled={!assignNetworkId || assignNetworkMutation.isPending}
            >
              {assignNetworkMutation.isPending ? t("people.assignDialog.assigning") : t("people.assignNetwork")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function detailOf(err: unknown, fallback: string): string {
  const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
  return detail ?? fallback;
}
