import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Globe, Laptop, Plus, Router, Server, Shield, ShieldAlert, Smartphone, Trash2, User, Users, X } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useTranslation } from "react-i18next";
import { groupsApi } from "@/api/networks";
import { cn } from "@/lib/utils";
import type { Network, PeerGroup } from "@/types/network";

export type GroupDetailTab = "members" | "networks" | "access";
export type GroupDetailAction = "members" | "addNetwork" | "assignNetwork";

interface Props {
  group: PeerGroup;
  networks: Network[];
  tab: GroupDetailTab;
  onTabChange: (t: GroupDetailTab) => void;
  /** Dialogs live on the page, like in Equipos. */
  onAction: (group: PeerGroup, action: GroupDetailAction) => void;
  embedded?: boolean;
}

const PEER_ICONS: Record<string, React.ReactNode> = {
  roadwarrior: <Laptop className="h-3.5 w-3.5" aria-hidden />,
  branch_office: <Router className="h-3.5 w-3.5" aria-hidden />,
  laptop: <Laptop className="h-3.5 w-3.5" aria-hidden />,
  ios: <Smartphone className="h-3.5 w-3.5" aria-hidden />,
  android: <Smartphone className="h-3.5 w-3.5" aria-hidden />,
  router: <Router className="h-3.5 w-3.5" aria-hidden />,
  server: <Server className="h-3.5 w-3.5" aria-hidden />,
  user: <User className="h-3.5 w-3.5" aria-hidden />,
};

function Section({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="rounded-m3-md border border-outline-variant bg-surface p-3.5">
      <h3 className="text-sm font-bold text-on-surface">{title}</h3>
      {hint && <p className="mt-0.5 mb-3 text-xs text-muted-fg">{hint}</p>}
      <div className={cn(hint ? "" : "mt-2.5")}>{children}</div>
    </div>
  );
}

export function GroupDetail({ group, networks, tab, onTabChange, onAction, embedded }: Props) {
  const { t } = useTranslation();
  const qc = useQueryClient();

  const members = useQuery({
    queryKey: ["group-members", group.id],
    queryFn: () => groupsApi.getMembers(group.id).then((r) => r.data),
  });

  const assignments = useQuery({
    queryKey: ["group-networks", group.id],
    queryFn: () => groupsApi.getNetworks(group.id).then((r) => r.data),
  });

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["groups"] });
    qc.invalidateQueries({ queryKey: ["group-members"] });
    qc.invalidateQueries({ queryKey: ["group-networks"] });
  };

  const removeMember = useMutation({
    mutationFn: (peerId: number) => groupsApi.removeMember(group.id, peerId),
    onSuccess: refresh,
  });

  const removeAssignment = useMutation({
    mutationFn: (networkId: number) => groupsApi.removeNetwork(group.id, networkId),
    onSuccess: refresh,
  });

  const memberList = members.data ?? [];
  const memberIds = new Set(memberList.map((m) => m.peer_id));
  // Networks owned by the members of this group: their policies decide who reaches them.
  const ownedNetworks = networks.filter((n) => n.peer_id !== null && memberIds.has(n.peer_id));

  return (
    <section
      aria-label={t("groupsPage.detail.label", { name: group.name })}
      className={cn("flex flex-col gap-4", !embedded && "rounded-m3-xl border border-outline-variant bg-surface-1 p-5")}
    >
      {/* ── Hero ─────────────────────────────────────────────────────────── */}
      <div className="flex items-start gap-3">
        <span
          className={cn(
            "flex size-12 shrink-0 items-center justify-center rounded-m3-lg text-sm font-extrabold uppercase",
            group.name === "All" ? "bg-primary/15 text-primary" : "bg-surface-2 text-on-surface-variant",
          )}
        >
          {group.name.slice(0, 2)}
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="truncate text-[22px] font-extrabold text-on-surface">{group.name}</h2>
            <span className="rounded-full bg-secondary-container px-2.5 py-0.5 text-[11px] font-bold text-on-secondary-container">
              {t("groupsPage.memberCount", { count: group.member_count })}
            </span>
          </div>
          <p className="mt-1 text-[13px] text-on-surface-variant">
            {group.description || t("groupsPage.detail.noDescription")}
          </p>
        </div>
      </div>

      {/* ── Tabs ─────────────────────────────────────────────────────────── */}
      <Tabs value={tab} onValueChange={(v) => onTabChange(v as GroupDetailTab)}>
        <TabsList className="w-full justify-start">
          <TabsTrigger value="members">{t("groupsPage.detail.tabs.members")}</TabsTrigger>
          <TabsTrigger value="networks">{t("groupsPage.detail.tabs.networks")}</TabsTrigger>
          <TabsTrigger value="access">{t("groupsPage.detail.tabs.access")}</TabsTrigger>
        </TabsList>

        {/* Miembros */}
        <TabsContent value="members" className="space-y-3">
          <Section
            title={t("groupsPage.detail.members.title")}
            hint={t("groupsPage.detail.members.hint")}
          >
            {members.isLoading ? (
              <p className="text-sm text-muted-fg">{t("groupsPage.detail.members.loading")}</p>
            ) : memberList.length === 0 ? (
              <p className="mb-3 text-sm text-on-surface-variant">
                {t("groupsPage.detail.members.empty")}
              </p>
            ) : (
              <ul className="mb-3 flex flex-col gap-1.5">
                {memberList.map((m) => (
                  <li key={m.peer_id} className="flex items-center gap-2.5 rounded-m3-md bg-surface-2 px-3 py-2.5 text-[13px]">
                    <span className="text-on-surface-variant">{PEER_ICONS[m.peer_type] ?? <Laptop className="h-3.5 w-3.5" aria-hidden />}</span>
                    <strong className="font-semibold text-on-surface">{m.peer_name}</strong>
                    <Badge variant="outline" className="text-[10px]">{m.peer_type}</Badge>
                    <code className="font-mono text-xs text-on-surface-variant">{m.assigned_ip}</code>
                    <button
                      type="button"
                      aria-label={t("groupsPage.detail.members.remove", { name: m.peer_name })}
                      onClick={() => removeMember.mutate(m.peer_id)}
                      disabled={removeMember.isPending}
                      className="ml-auto rounded-full p-1 text-on-surface-variant hover:bg-danger/10 hover:text-danger disabled:opacity-50"
                    >
                      <X className="size-3.5" aria-hidden />
                    </button>
                  </li>
                ))}
              </ul>
            )}
            <Button variant="outline" size="sm" onClick={() => onAction(group, "members")} className="rounded-full">
              <Plus className="mr-1.5 size-4" aria-hidden />
              {t("groupsPage.detail.members.add")}
            </Button>
          </Section>
        </TabsContent>

        {/* Redes */}
        <TabsContent value="networks" className="space-y-3">
          <Section
            title={t("groupsPage.detail.networks.title")}
            hint={t("groupsPage.detail.networks.hint")}
          >
            {members.isLoading ? (
              <p className="text-sm text-muted-fg">{t("common.loading")}</p>
            ) : ownedNetworks.length === 0 ? (
              <p className="mb-3 text-sm text-on-surface-variant">
                {t("groupsPage.detail.networks.empty")}
              </p>
            ) : (
              <ul className="mb-3 flex flex-col gap-1.5">
                {ownedNetworks.map((net) => {
                  const gateway = memberList.find((m) => m.peer_id === net.peer_id);
                  return (
                    <li key={net.id} className="flex flex-wrap items-center gap-2.5 rounded-m3-md bg-surface-2 px-3 py-2.5 text-[13px]">
                      <Globe className="size-4 shrink-0 text-on-surface-variant" aria-hidden />
                      <strong className="font-semibold text-on-surface">{net.name}</strong>
                      <code className="rounded bg-surface px-1.5 py-0.5 font-mono text-xs text-on-surface-variant">{net.subnet}</code>
                      {gateway && (
                        <span className="text-xs text-on-surface-variant">{t("groupsPage.detail.networks.via", { name: gateway.peer_name })}</span>
                      )}
                      <Badge variant="outline" className="ml-auto text-[10px]">{net.network_type}</Badge>
                    </li>
                  );
                })}
              </ul>
            )}
            <Button variant="outline" size="sm" onClick={() => onAction(group, "addNetwork")} className="rounded-full">
              <Plus className="mr-1.5 size-4" aria-hidden />
              {t("groupsPage.detail.networks.add")}
            </Button>
          </Section>
        </TabsContent>

        {/* Accesos */}
        <TabsContent value="access" className="space-y-3">
          <Section
            title={t("groupsPage.detail.access.title")}
            hint={t("groupsPage.detail.access.hint")}
          >
            {assignments.isLoading ? (
              <p className="text-sm text-muted-fg">{t("common.loading")}</p>
            ) : (assignments.data ?? []).length === 0 ? (
              <p className="mb-3 text-sm text-on-surface-variant">
                {t("groupsPage.detail.access.empty")}
              </p>
            ) : (
              <ul className="mb-3 flex flex-col gap-1.5">
                {(assignments.data ?? []).map((a) => (
                  <li key={a.id} className="flex flex-wrap items-center gap-2.5 rounded-m3-md bg-surface-2 px-3 py-2.5 text-[13px]">
                    {a.action === "allow" ? (
                      <Shield className="size-4 shrink-0 text-success" aria-hidden />
                    ) : (
                      <ShieldAlert className="size-4 shrink-0 text-danger" aria-hidden />
                    )}
                    <strong className="font-semibold text-on-surface">{a.network_name}</strong>
                    <code className="rounded bg-surface px-1.5 py-0.5 font-mono text-xs text-on-surface-variant">{a.subnet}</code>
                    <Badge variant={a.action === "allow" ? "default" : "destructive"} className="text-[10px]">
                      {a.action === "allow" ? t("groupsPage.detail.access.allow") : t("groupsPage.detail.access.deny")}
                    </Badge>
                    <Badge variant="outline" className="text-[10px]">{a.network_type}</Badge>
                    <button
                      type="button"
                      aria-label={t("groupsPage.detail.access.remove", { name: a.network_name })}
                      onClick={() => removeAssignment.mutate(a.network_id)}
                      disabled={removeAssignment.isPending}
                      className="ml-auto rounded-full p-1 text-on-surface-variant hover:bg-danger/10 hover:text-danger disabled:opacity-50"
                    >
                      <Trash2 className="size-3.5" aria-hidden />
                    </button>
                  </li>
                ))}
              </ul>
            )}
            <Button variant="outline" size="sm" onClick={() => onAction(group, "assignNetwork")} className="rounded-full">
              <Plus className="mr-1.5 size-4" aria-hidden />
              {t("groupsPage.detail.access.assign")}
            </Button>
          </Section>
        </TabsContent>
      </Tabs>
    </section>
  );
}
