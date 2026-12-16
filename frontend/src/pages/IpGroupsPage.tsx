import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { FirewallTabs } from "@/pages/access/FirewallTabs";
import { ipGroupsApi } from "@/api/ip-groups";
import { networksApi } from "@/api/networks";
import { errorText } from "@/pages/sync/errors";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Plus, Trash2, Edit, Server, MapPin, X, Globe, RefreshCw } from "lucide-react";
import { parseServerDate } from "@/api/alerts";
import { isValidDomain } from "@/lib/domain";
import type {
  IpGroup,
  IpGroupDomain,
  IpGroupDomainInput,
  IpGroupEntry,
  IpGroupEntryInput,
  ResourceProtocol,
} from "@/types/ip-group";
import type { Network } from "@/types/network";

type DestinationKind = "ip" | "domain";

interface EntryDraft {
  kind: DestinationKind;
  /** The IP/CIDR or the domain, depending on `kind`. */
  ip_address: string;
  label: string;
  protocol: ResourceProtocol;
  port_start: string;
  port_end: string;
  /** Domains only: accept private answers from the public DNS. */
  trust: boolean;
}

const EMPTY_DRAFT: EntryDraft = {
  kind: "ip",
  ip_address: "",
  label: "",
  protocol: "tcp",
  port_start: "",
  port_end: "",
  trust: false,
};

type DraftPayload = { entry?: IpGroupEntryInput; domain?: IpGroupDomainInput; error?: string };

function draftToPayload(draft: EntryDraft, t: TFunction): DraftPayload {
  const value = draft.ip_address.trim();
  const isDomain = draft.kind === "domain";
  if (!value) return { error: t(isDomain ? "resources.errors.domainRequired" : "resources.errors.ipRequired") };
  if (isDomain && !isValidDomain(value)) return { error: t("resources.errors.domainInvalid") };
  const label = draft.label.trim() || null;
  const start = draft.port_start.trim();
  const end = draft.port_end.trim() || start;
  let ports: Pick<IpGroupEntryInput, "protocol" | "port_start" | "port_end"> = {};
  if (start) {
    const from = Number(start);
    const to = Number(end);
    if (!Number.isInteger(from) || !Number.isInteger(to)) return { error: t("resources.errors.portNotNumber") };
    if (from < 1 || to > 65535) return { error: t("resources.errors.portRange") };
    if (from > to) return { error: t("resources.errors.portOrder") };
    ports = { protocol: draft.protocol, port_start: from, port_end: to };
  }
  if (isDomain) return { domain: { name: value, ...ports, label, ...(draft.trust ? { trust_public_private: true } : {}) } };
  return { entry: { ip_address: value, ...ports, label } };
}

function portText(p: { protocol?: ResourceProtocol | null; port_start?: number | null; port_end?: number | null }): string | null {
  if (p.port_start == null) return null;
  return `${p.protocol}/${p.port_start === p.port_end ? p.port_start : `${p.port_start}-${p.port_end}`}`;
}

function EntryDraftForm({
  draft,
  onChange,
  onSubmit,
  error,
  disabled,
}: {
  draft: EntryDraft;
  onChange: (next: EntryDraft) => void;
  onSubmit: () => void;
  error: string;
  disabled?: boolean;
}) {
  const { t } = useTranslation();
  const field = "min-h-9 rounded-md border border-outline-variant bg-surface px-3 text-sm text-on-surface";
  const hasPort = draft.port_start.trim().length > 0;
  const isDomain = draft.kind === "domain";
  const kindButton = (kind: DestinationKind, text: string) => (
    <button
      type="button"
      aria-pressed={draft.kind === kind}
      onClick={() => onChange({ ...draft, kind })}
      className={`min-h-8 rounded-full px-3 text-xs font-semibold ${
        draft.kind === kind ? "bg-primary text-on-primary" : "text-on-surface-variant hover:bg-surface-2"
      }`}
    >
      {text}
    </button>
  );
  return (
    <div className="space-y-2">
      <div role="group" aria-label={t("resources.entry.kindLabel")} className="inline-flex gap-1 rounded-full border border-outline-variant p-0.5">
        {kindButton("ip", t("resources.entry.kindIp"))}
        {kindButton("domain", t("resources.entry.kindDomain"))}
      </div>
      <div className="flex flex-wrap items-end gap-2">
        <div className="space-y-1">
          <Label htmlFor="entry-ip" className="text-xs">
            {isDomain ? t("resources.entry.domain") : t("resources.entry.ipOrCidr")}
          </Label>
          <Input
            id="entry-ip"
            value={draft.ip_address}
            onChange={(e) => onChange({ ...draft, ip_address: e.target.value })}
            placeholder={isDomain ? t("resources.entry.domainPlaceholder") : "192.168.70.4"}
            className={`${field} ${isDomain ? "w-64" : ""}`}
          />
        </div>
        <div className="space-y-1">
          <Label htmlFor="entry-port" className="text-xs">{t("resources.entry.port")}</Label>
          <Input
            id="entry-port"
            value={draft.port_start}
            onChange={(e) => onChange({ ...draft, port_start: e.target.value })}
            placeholder={t("resources.entry.portPlaceholder")}
            inputMode="numeric"
            className={`${field} w-24`}
          />
        </div>
        <div className="space-y-1">
          <Label htmlFor="entry-port-end" className="text-xs">{t("resources.entry.portEnd")}</Label>
          <Input
            id="entry-port-end"
            value={draft.port_end}
            onChange={(e) => onChange({ ...draft, port_end: e.target.value })}
            placeholder="—"
            inputMode="numeric"
            className={`${field} w-24`}
          />
        </div>
        <div className="space-y-1">
          <Label htmlFor="entry-protocol" className="text-xs">{t("resources.entry.protocol")}</Label>
          <Select
            value={draft.protocol}
            onValueChange={(v) => onChange({ ...draft, protocol: v as ResourceProtocol })}
            disabled={!hasPort}
          >
            <SelectTrigger id="entry-protocol" className="w-28">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="tcp">TCP</SelectItem>
              <SelectItem value="udp">UDP</SelectItem>
              <SelectItem value="both">{t("resources.entry.protocolBoth")}</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <div className="space-y-1">
          <Label htmlFor="entry-label" className="text-xs">{t("resources.entry.name")}</Label>
          <Input
            id="entry-label"
            value={draft.label}
            onChange={(e) => onChange({ ...draft, label: e.target.value })}
            placeholder="db"
            className={`${field} w-28`}
          />
        </div>
        <Button size="sm" onClick={onSubmit} disabled={disabled} aria-label={t("resources.entry.add")}>
          <Plus className="h-4 w-4" />
        </Button>
      </div>
      {error && <p className="text-xs text-danger">{error}</p>}
      <p className="text-xs text-on-surface-variant">
        {t("resources.entry.hint")}
      </p>
      {isDomain && <p className="text-xs text-on-surface-variant">{t("resources.entry.domainHint")}</p>}
      {isDomain && (
        <div className="space-y-1">
          <label className="flex items-center gap-2 text-xs">
            <input
              type="checkbox"
              checked={draft.trust}
              onChange={(e) => onChange({ ...draft, trust: e.target.checked })}
            />
            {t("resources.domain.trust")}
          </label>
          {draft.trust && <p className="text-xs text-warning" role="note">{t("resources.domain.trustWarning")}</p>}
        </div>
      )}
    </div>
  );
}

function EntryRow({ entry, onDelete, deleting }: { entry: IpGroupEntry; onDelete: () => void; deleting?: boolean }) {
  const { t } = useTranslation();
  return (
    <div className="flex items-center gap-2 text-sm bg-surface-2/30 rounded-md px-3 py-1.5">
      <Server className="h-3 w-3 text-on-surface-variant shrink-0" />
      <code className="font-mono text-xs">{entry.ip_address}</code>
      {entry.port_label ? (
        <Badge variant="outline" className="text-xs py-0 font-mono">{entry.port_label}</Badge>
      ) : (
        <span className="text-[11px] text-on-surface-variant">{t("resources.entry.allPorts")}</span>
      )}
      {entry.label && <Badge variant="secondary" className="text-xs py-0">{entry.label}</Badge>}
      <button
        onClick={onDelete}
        disabled={deleting}
        aria-label={t("resources.entry.remove", { ip: entry.ip_address })}
        className="ml-auto grid h-8 w-8 place-items-center rounded-full text-on-surface-variant hover:bg-danger/10 hover:text-danger disabled:opacity-50"
      >
        <X className="h-4 w-4" aria-hidden="true" />
      </button>
    </div>
  );
}

function DomainRow({
  domain,
  onDelete,
  deleting,
  onTrust,
}: {
  domain: IpGroupDomain;
  onDelete: () => void;
  deleting?: boolean;
  onTrust?: (trust: boolean) => void;
}) {
  const { t } = useTranslation();
  const ips = domain.resolved_ips ?? [];
  const dropped = domain.dropped ?? [];
  const stale = dropped.filter((d) => d.reason === "stale");
  const rejected = dropped.filter((d) => d.reason !== "stale");
  const listOf = (items: { ip: string; reason: string }[]) =>
    items.map((d) => `${d.ip} (${t(`resources.domain.reason.${d.reason}`, { defaultValue: d.reason })})`).join(", ");
  return (
    <div className="text-sm bg-surface-2/30 rounded-md px-3 py-1.5 space-y-1" data-testid={`domain-${domain.id}`}>
      <div className="flex items-center gap-2">
        <Globe className="h-3 w-3 text-on-surface-variant shrink-0" aria-hidden="true" />
        <code className="font-mono text-xs">{domain.name}</code>
        {domain.port_label ? (
          <Badge variant="outline" className="text-xs py-0 font-mono">{domain.port_label}</Badge>
        ) : (
          <span className="text-[11px] text-on-surface-variant">{t("resources.entry.allPorts")}</span>
        )}
        {domain.wildcard && <Badge variant="secondary" className="text-xs py-0">{t("resources.domain.dnsOnly")}</Badge>}
        {domain.label && <Badge variant="secondary" className="text-xs py-0">{domain.label}</Badge>}
        <button
          onClick={onDelete}
          disabled={deleting}
          aria-label={t("resources.domain.remove", { name: domain.name })}
          className="ml-auto grid h-8 w-8 place-items-center rounded-full text-on-surface-variant hover:bg-danger/10 hover:text-danger disabled:opacity-50"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>
      {domain.wildcard ? (
        <p className="text-[11px] text-on-surface-variant">{t("resources.domain.wildcardNote")}</p>
      ) : (
        <div className="space-y-0.5 pl-5">
          {ips.length > 0 && (
            <ul className="flex flex-wrap gap-1" aria-label={domain.name}>
              {ips.map((ip) => (
                <li key={ip}>
                  <code
                    className={`font-mono text-[11px] rounded px-1 ${ip.includes(":") ? "text-on-surface-variant line-through" : "bg-surface-2"}`}
                    title={ip.includes(":") ? t("resources.domain.ipv6") : undefined}
                  >
                    {ip}
                  </code>
                </li>
              ))}
            </ul>
          )}
          {ips.some((ip) => ip.includes(":")) && (
            <p className="text-[11px] text-on-surface-variant">{t("resources.domain.ipv6")}</p>
          )}
          <p className="text-[11px] text-on-surface-variant">
            {domain.resolved_at
              ? t("resources.domain.resolvedAt", { when: parseServerDate(domain.resolved_at).toLocaleString() })
              : !domain.last_error && t("resources.domain.pending")}
          </p>
          {domain.last_error && (
            <p className="text-[11px] text-danger" role="alert">
              {t("resources.domain.error", { error: domain.last_error })}
              {ips.length > 0 && <> {t("resources.domain.keptIps")}</>}
            </p>
          )}
          {stale.length > 0 && (
            <p className="text-[11px] text-danger">{t("resources.domain.staleDropped", { list: stale.map((d) => d.ip).join(", ") })}</p>
          )}
          {rejected.length > 0 && (
            <p className="text-[11px] text-warning">{t("resources.domain.dropped", { list: listOf(rejected) })}</p>
          )}
          {onTrust && (
            <label className="flex items-center gap-2 text-[11px] text-on-surface-variant">
              <input
                type="checkbox"
                checked={!!domain.trust_public_private}
                onChange={(e) => onTrust(e.target.checked)}
              />
              {t("resources.domain.trust")}
            </label>
          )}
          {domain.trust_public_private && <p className="text-[11px] text-warning">{t("resources.domain.trustWarning")}</p>}
        </div>
      )}
    </div>
  );
}

type RemoveTarget = { groupId: number; kind: DestinationKind; id: number; target: string };

export function IpGroupsPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [entryToDelete, setEntryToDelete] = useState<RemoveTarget | null>(null);
  const [viewingGroupId, setViewingGroupId] = useState<number | null>(null);

  const { data: ipGroups = [], isLoading } = useQuery({
    queryKey: ["ip-groups"],
    queryFn: () => ipGroupsApi.list().then((r) => r.data),
    // While a resource with domains is open, keep its resolution fresh (the hub resolves in the background).
    refetchInterval: (query) =>
      viewingGroupId !== null &&
      (query.state.data ?? []).some((g) => g.id === viewingGroupId && (g.domains?.length ?? 0) > 0)
        ? 10_000
        : false,
  });

  const { data: networks = [] } = useQuery({
    queryKey: ["networks"],
    queryFn: () => networksApi.list().then((r) => r.data),
  });

  // ── Dialogs ──
  const [showCreate, setShowCreate] = useState(false);
  // Always the fresh copy from the list, so new destinations and resolutions show up.
  const viewingGroup = ipGroups.find((g) => g.id === viewingGroupId) ?? null;
  const setViewingGroup = (g: IpGroup | null) => setViewingGroupId(g ? g.id : null);
  const [deleteConfirm, setDeleteConfirm] = useState<IpGroup | null>(null);

  // ── Create form ──
  const [newName, setNewName] = useState("");
  const [newNetworkId, setNewNetworkId] = useState("");
  const [newDescription, setNewDescription] = useState("");
  const [newEntries, setNewEntries] = useState<IpGroupEntryInput[]>([]);
  const [newDomains, setNewDomains] = useState<IpGroupDomainInput[]>([]);
  const [newDraft, setNewDraft] = useState<EntryDraft>(EMPTY_DRAFT);
  const [newDraftError, setNewDraftError] = useState("");

  // ── Detail (viewing) form ──
  const [detailDraft, setDetailDraft] = useState<EntryDraft>(EMPTY_DRAFT);
  const [detailDraftError, setDetailDraftError] = useState("");

  // ── Mutations ──
  const createMutation = useMutation({
    mutationFn: (data: Parameters<typeof ipGroupsApi.create>[0]) => ipGroupsApi.create(data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["ip-groups"] });
      resetCreateForm();
      setShowCreate(false);
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: number) => ipGroupsApi.delete(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["ip-groups"] });
      setDeleteConfirm(null);
    },
  });

  const addEntryMutation = useMutation({
    mutationFn: ({ groupId, entry }: { groupId: number; entry: IpGroupEntryInput }) =>
      ipGroupsApi.addEntry(groupId, entry),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["ip-groups"] });
      setDetailDraft(EMPTY_DRAFT);
      setDetailDraftError("");
    },
    onError: (err) => setDetailDraftError(errorText(err)),
  });

  const addDomainMutation = useMutation({
    mutationFn: ({ groupId, domain }: { groupId: number; domain: IpGroupDomainInput }) =>
      ipGroupsApi.addDomain(groupId, domain),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["ip-groups"] });
      setDetailDraft({ ...EMPTY_DRAFT, kind: "domain" });
      setDetailDraftError("");
    },
    onError: (err) => setDetailDraftError(errorText(err)),
  });

  const deleteEntryMutation = useMutation({
    mutationFn: ({ groupId, kind, id }: RemoveTarget) =>
      kind === "domain" ? ipGroupsApi.deleteDomain(groupId, id) : ipGroupsApi.deleteEntry(groupId, id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["ip-groups"] }),
  });

  const trustMutation = useMutation({
    mutationFn: ({ groupId, domainId, trust }: { groupId: number; domainId: number; trust: boolean }) =>
      ipGroupsApi.updateDomain(groupId, domainId, { trust_public_private: trust }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["ip-groups"] }),
  });

  const resolveMutation = useMutation({
    mutationFn: (groupId: number) => ipGroupsApi.resolve(groupId),
  });

  const resetCreateForm = () => {
    setNewName("");
    setNewNetworkId("");
    setNewDescription("");
    setNewEntries([]);
    setNewDomains([]);
    setNewDraft(EMPTY_DRAFT);
    setNewDraftError("");
  };

  const handleAddEntryToForm = () => {
    const { entry, domain, error } = draftToPayload(newDraft, t);
    if (error) {
      setNewDraftError(error);
      return;
    }
    if (domain) {
      const name = domain.name.toLowerCase().replace(/\.$/, "");
      if (newDomains.some((d) => d.name.toLowerCase().replace(/\.$/, "") === name && (d.port_start ?? null) === (domain.port_start ?? null))) {
        setNewDraftError(t("resources.errors.duplicate"));
        return;
      }
      setNewDraftError("");
      setNewDomains((prev) => [...prev, domain]);
      setNewDraft({ ...EMPTY_DRAFT, kind: "domain" });
      return;
    }
    if (!entry) return;
    if (newEntries.some((e) => e.ip_address === entry.ip_address && (e.port_start ?? null) === (entry.port_start ?? null))) {
      setNewDraftError(t("resources.errors.duplicate"));
      return;
    }
    setNewDraftError("");
    setNewEntries((prev) => [...prev, entry]);
    setNewDraft(EMPTY_DRAFT);
  };

  const handleCreate = () => {
    if (!newName || !newNetworkId) return;
    createMutation.mutate({
      name: newName,
      network_id: parseInt(newNetworkId),
      description: newDescription || undefined,
      entries: newEntries,
      ...(newDomains.length > 0 ? { domains: newDomains } : {}),
    });
  };

  const handleAddEntry = () => {
    if (!viewingGroup) return;
    const { entry, domain, error } = draftToPayload(detailDraft, t);
    if (error) {
      setDetailDraftError(error);
      return;
    }
    if (domain) addDomainMutation.mutate({ groupId: viewingGroup.id, domain });
    else if (entry) addEntryMutation.mutate({ groupId: viewingGroup.id, entry });
  };

  const viewingDomains = viewingGroup?.domains ?? [];
  const hasExactDomains = viewingDomains.some((d) => !d.wildcard);

  return (
    <div className="space-y-4">
      <FirewallTabs />
      {/* ── Explanation ── */}
      <Card className="border-primary/20 bg-primary/5">
        <CardContent className="p-4">
          <div className="flex items-start gap-3">
            <Server className="h-5 w-5 text-primary mt-0.5 shrink-0" />
            <div>
              <p className="font-semibold text-sm">{t("resources.title")}</p>
              <p className="text-xs text-on-surface-variant mt-0.5">
                {t("resources.intro")}
              </p>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* ── Create form ── */}
      {showCreate && (
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="text-sm flex items-center gap-2">
              <Plus className="h-4 w-4" /> {t("resources.new")}
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <Label className="text-xs">{t("resources.form.name")}</Label>
                <Input value={newName} onChange={(e) => setNewName(e.target.value)} placeholder={t("resources.form.namePlaceholder")} />
              </div>
              <div className="space-y-1">
                <Label className="text-xs">{t("resources.form.network")}</Label>
                <Select value={newNetworkId} onValueChange={setNewNetworkId}>
                  <SelectTrigger><SelectValue placeholder={t("resources.form.networkPlaceholder")} /></SelectTrigger>
                  <SelectContent>
                    {networks.map((n: Network) => (
                      <SelectItem key={n.id} value={String(n.id)}>
                        {n.name} ({n.subnet})
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>
            <div className="space-y-1">
              <Label className="text-xs">{t("resources.form.description")}</Label>
              <Input value={newDescription} onChange={(e) => setNewDescription(e.target.value)} placeholder={t("resources.form.descriptionPlaceholder")} />
            </div>

            <div className="space-y-2">
              <Label className="text-xs">{t("resources.form.entries")}</Label>
              <EntryDraftForm
                draft={newDraft}
                onChange={setNewDraft}
                onSubmit={handleAddEntryToForm}
                error={newDraftError}
              />
              {newEntries.length > 0 && (
                <div className="space-y-1 mt-2">
                  {newEntries.map((e, i) => (
                    <div key={`${e.ip_address}-${e.port_start ?? "all"}-${i}`} className="flex items-center gap-2 text-sm bg-surface-2/30 rounded-md px-3 py-1.5">
                      <Server className="h-3 w-3 text-on-surface-variant" />
                      <code className="font-mono text-xs">{e.ip_address}</code>
                      {e.port_start != null && (
                        <Badge variant="outline" className="text-xs py-0 font-mono">
                          {e.protocol}/{e.port_start === e.port_end ? e.port_start : `${e.port_start}-${e.port_end}`}
                        </Badge>
                      )}
                      {e.port_start == null && <span className="text-[11px] text-on-surface-variant">{t("resources.entry.allPorts")}</span>}
                      {e.label && <Badge variant="secondary" className="text-xs py-0">{e.label}</Badge>}
                      <button onClick={() => setNewEntries((prev) => prev.filter((_, j) => j !== i))} className="ml-auto text-on-surface-variant hover:text-danger">
                        <X className="h-3 w-3" />
                      </button>
                    </div>
                  ))}
                </div>
              )}
              {newDomains.length > 0 && (
                <div className="space-y-1 mt-2">
                  {newDomains.map((d, i) => (
                    <div key={`${d.name}-${d.port_start ?? "all"}-${i}`} className="flex items-center gap-2 text-sm bg-surface-2/30 rounded-md px-3 py-1.5">
                      <Globe className="h-3 w-3 text-on-surface-variant" aria-hidden="true" />
                      <code className="font-mono text-xs">{d.name}</code>
                      {portText(d) ? (
                        <Badge variant="outline" className="text-xs py-0 font-mono">{portText(d)}</Badge>
                      ) : (
                        <span className="text-[11px] text-on-surface-variant">{t("resources.entry.allPorts")}</span>
                      )}
                      {d.name.trim().startsWith("*.") && (
                        <Badge variant="secondary" className="text-xs py-0">{t("resources.domain.dnsOnly")}</Badge>
                      )}
                      {d.label && <Badge variant="secondary" className="text-xs py-0">{d.label}</Badge>}
                      <button
                        onClick={() => setNewDomains((prev) => prev.filter((_, j) => j !== i))}
                        aria-label={t("resources.domain.remove", { name: d.name })}
                        className="ml-auto text-on-surface-variant hover:text-danger"
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {createMutation.isError && (
              <p className="text-xs text-danger" role="alert">{errorText(createMutation.error)}</p>
            )}

            <div className="flex gap-2 justify-end">
              <Button variant="outline" size="sm" onClick={() => { setShowCreate(false); resetCreateForm(); }}>
                {t("common.cancel")}
              </Button>
              <Button size="sm" onClick={handleCreate} disabled={createMutation.isPending || !newName || !newNetworkId}>
                {t("resources.create")}
              </Button>
            </div>
          </CardContent>
        </Card>
      )}

      {/* ── Resources list ── */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between py-3">
          <div>
            <CardTitle className="text-sm flex items-center gap-2">
              <MapPin className="h-4 w-4" /> {t("resources.title")}
            </CardTitle>
            <CardDescription className="text-xs mt-0.5">
              {t("resources.count", { count: ipGroups.length })}
            </CardDescription>
          </div>
          <Button size="sm" variant="outline" onClick={() => setShowCreate(true)}>
            <Plus className="h-4 w-4 mr-1" /> {t("resources.new")}
          </Button>
        </CardHeader>
        <CardContent className="p-0">
          {isLoading ? (
            <p className="px-6 py-8 text-center text-sm text-on-surface-variant">{t("resources.loading")}</p>
          ) : ipGroups.length === 0 ? (
            <p className="px-6 py-8 text-center text-sm text-on-surface-variant">
              {t("resources.empty")}
            </p>
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b bg-surface-2/40">
                  <th className="text-left px-4 py-2 font-medium">{t("resources.col.name")}</th>
                  <th className="text-left px-4 py-2 font-medium">{t("resources.col.network")}</th>
                  <th className="text-left px-4 py-2 font-medium">{t("resources.col.entries")}</th>
                  <th className="text-left px-4 py-2 font-medium">{t("resources.col.description")}</th>
                  <th className="text-right px-4 py-2 font-medium">{t("resources.col.actions")}</th>
                </tr>
              </thead>
              <tbody>
                {ipGroups.map((g: IpGroup) => (
                  <tr key={g.id} className="border-b last:border-0 hover:bg-surface-2/10 transition-colors">
                    <td className="px-4 py-2 font-medium">
                      <button
                        className="text-left hover:text-primary transition-colors"
                        onClick={() => setViewingGroup(g)}
                      >
                        {g.name}
                      </button>
                    </td>
                    <td className="px-4 py-2">
                      <span className="text-on-surface-variant text-xs">{g.network_name}</span>
                      <code className="text-xs ml-1 font-mono">{g.subnet}</code>
                    </td>
                    <td className="px-4 py-2">
                      <Badge variant="secondary" className="text-xs">{g.entry_count + (g.domain_count ?? 0)}</Badge>
                    </td>
                    <td className="px-4 py-2 text-xs text-on-surface-variant max-w-[200px] truncate">
                      {g.description || "—"}
                    </td>
                    <td className="px-4 py-2 text-right">
                      <div className="flex items-center justify-end gap-1">
                        <Button variant="ghost" size="icon" onClick={() => setViewingGroup(g)}>
                          <Edit className="h-4 w-4" />
                        </Button>
                        <Button variant="ghost" size="icon" onClick={() => setDeleteConfirm(g)}>
                          <Trash2 className="h-4 w-4 text-danger" />
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </CardContent>
      </Card>

      {/* ── Resource detail dialog ── */}
      <Dialog open={!!viewingGroup} onOpenChange={(open) => {
        if (!open) {
          setViewingGroup(null);
          setDetailDraft(EMPTY_DRAFT);
          setDetailDraftError("");
          resolveMutation.reset();
        }
      }}>
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <MapPin className="h-4 w-4" />
              {viewingGroup?.name}
            </DialogTitle>
            <DialogDescription>
              {viewingGroup?.network_name} ({viewingGroup?.subnet})
              {viewingGroup?.description && ` — ${viewingGroup.description}`}
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-3">
            <EntryDraftForm
              draft={detailDraft}
              onChange={setDetailDraft}
              onSubmit={handleAddEntry}
              error={detailDraftError}
              disabled={addEntryMutation.isPending || addDomainMutation.isPending}
            />

            {viewingGroup?.entries.length === 0 && viewingDomains.length === 0 && (
              <p className="text-xs text-on-surface-variant text-center py-2">{t("resources.entry.none")}</p>
            )}

            <div className="space-y-1">
              {viewingGroup?.entries.map((e: IpGroupEntry) => (
                <EntryRow
                  key={e.id}
                  entry={e}
                  deleting={deleteEntryMutation.isPending}
                  onDelete={() =>
                    setEntryToDelete({
                      groupId: viewingGroup.id,
                      kind: "ip",
                      id: e.id,
                      target: `${e.ip_address}${e.port_label ? ` (${e.port_label})` : ""}`,
                    })
                  }
                />
              ))}
              {viewingDomains.map((d) => (
                <DomainRow
                  key={`d-${d.id}`}
                  domain={d}
                  deleting={deleteEntryMutation.isPending}
                  onTrust={
                    viewingGroup
                      ? (trust) => trustMutation.mutate({ groupId: viewingGroup.id, domainId: d.id, trust })
                      : undefined
                  }
                  onDelete={() =>
                    viewingGroup &&
                    setEntryToDelete({
                      groupId: viewingGroup.id,
                      kind: "domain",
                      id: d.id,
                      target: `${d.name}${d.port_label ? ` (${d.port_label})` : ""}`,
                    })
                  }
                />
              ))}
            </div>

            {viewingDomains.length > 0 && (
              <div className="space-y-2 border-t border-outline-variant pt-3">
                <p className="text-xs text-on-surface-variant">{t("resources.domain.dnsNote")}</p>
                {hasExactDomains && <p className="text-xs text-on-surface-variant">{t("resources.domain.bestEffort")}</p>}
                {hasExactDomains && (
                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => viewingGroup && resolveMutation.mutate(viewingGroup.id)}
                      disabled={resolveMutation.isPending}
                    >
                      <RefreshCw className="h-4 w-4 mr-1" aria-hidden="true" /> {t("resources.domain.resolveNow")}
                    </Button>
                    {resolveMutation.isSuccess && (
                      <span className="text-xs text-on-surface-variant" role="status">{t("resources.domain.resolveQueued")}</span>
                    )}
                    {resolveMutation.isError && (
                      <span className="text-xs text-danger" role="alert">{errorText(resolveMutation.error)}</span>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={entryToDelete !== null}
        danger
        busy={deleteEntryMutation.isPending}
        title={t("resources.removeEntry.title", { target: entryToDelete?.target ?? "" })}
        body={t("resources.removeEntry.body")}
        action={t("resources.removeEntry.action")}
        onCancel={() => setEntryToDelete(null)}
        onConfirm={() => {
          if (!entryToDelete) return;
          deleteEntryMutation.mutate(entryToDelete, { onSettled: () => setEntryToDelete(null) });
        }}
      />

      {/* ── Delete confirmation ── */}
      <Dialog open={!!deleteConfirm} onOpenChange={(open) => !open && setDeleteConfirm(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("resources.delete.title")}</DialogTitle>
            <DialogDescription>
              {t("resources.delete.description", { name: deleteConfirm?.name ?? "" })}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDeleteConfirm(null)}>{t("common.cancel")}</Button>
            <Button variant="destructive" onClick={() => deleteConfirm && deleteMutation.mutate(deleteConfirm.id)}>
              {t("resources.delete.confirm")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
