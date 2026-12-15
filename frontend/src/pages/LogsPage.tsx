import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { connectionLogsApi } from "@/api/connection-logs";
import { peersApi } from "@/api/peers";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  RefreshCw,
  AlertTriangle,
  AlertCircle,
  Info,
  XCircle,
  ChevronDown,
  ChevronRight,
  Activity,
  CheckCircle2,
  Shield,
  ShieldCheck,
  ShieldX,
  Network,
  Router,
  Globe,
  History,
  ArrowLeftRight,
  type LucideIcon,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { AuditTab } from "@/pages/logs/AuditTab";
import { FlowsTab } from "@/pages/logs/FlowsTab";
import type { ConnectionLog } from "@/types/connection-log";
import type { Peer } from "@/types/peer";

// ─── Severity config ──────────────────────────────────────────────────────────

const severityConfig: Record<string, { icon: React.ReactNode; color: string; labelKey: string }> = {
  info:     { icon: <Info     className="h-4 w-4" />, color: "text-blue-400",   labelKey: "activity.severity.info" },
  warning:  { icon: <AlertTriangle className="h-4 w-4" />, color: "text-yellow-400", labelKey: "activity.severity.warning"  },
  error:    { icon: <AlertCircle   className="h-4 w-4" />, color: "text-orange-400", labelKey: "activity.severity.error"    },
  critical: { icon: <XCircle       className="h-4 w-4" />, color: "text-red-400",    labelKey: "activity.severity.critical" },
};

const eventTypeLabelKeys: Record<string, string> = {
  handshake:        "activity.eventTypes.handshake",
  disconnect:       "activity.eventTypes.disconnect",
  timeout:          "activity.eventTypes.timeout",
  firewall_block:   "activity.eventTypes.firewallBlock",
  config_applied:   "activity.eventTypes.configApplied",
  interface_up:     "activity.eventTypes.interfaceUp",
  interface_down:   "activity.eventTypes.interfaceDown",
  error:            "activity.eventTypes.error",
  policy_compiled:  "activity.eventTypes.policyCompiled",
  iptables_applied: "activity.eventTypes.iptablesApplied",
};

// ─── Log row (expandable) ─────────────────────────────────────────────────────

function LogRow({ log }: { log: ConnectionLog }) {
  const { t } = useTranslation();
  const [expanded, setExpanded] = useState(false);
  const hasDetails = log.details && log.details !== "null";
  const severity = severityConfig[log.severity] || severityConfig.info;

  return (
    <>
      <tr
        className="border-b last:border-0 hover:bg-surface-2/20 cursor-pointer"
        onClick={() => hasDetails && setExpanded(!expanded)}
      >
        <td className="px-4 py-2">
          <div className="flex items-center gap-2">
            {hasDetails ? (
              expanded
                ? <ChevronDown  className="h-4 w-4 text-on-surface-variant" />
                : <ChevronRight className="h-4 w-4 text-on-surface-variant" />
            ) : (
              <span className="w-4" />
            )}
            <span className={severity.color}>{severity.icon}</span>
          </div>
        </td>
        <td className="px-4 py-2 text-xs text-on-surface-variant font-mono">
          {new Date(log.timestamp).toLocaleString()}
        </td>
        <td className="px-4 py-2">
          <Badge variant="outline" className="text-xs">
            {eventTypeLabelKeys[log.event_type] ? t(eventTypeLabelKeys[log.event_type]) : log.event_type}
          </Badge>
        </td>
        <td className="px-4 py-2">
          <Badge
            variant={log.severity === "critical" ? "destructive" : log.severity === "error" ? "default" : "secondary"}
            className="text-xs"
          >
            {t(severity.labelKey)}
          </Badge>
        </td>
        <td className="px-4 py-2">
          <div className="flex items-center gap-2">
            {log.peer_name && <span className="font-medium text-sm">{log.peer_name}</span>}
            {log.peer_ip   && <span className="text-xs font-mono text-on-surface-variant">{log.peer_ip}</span>}
          </div>
        </td>
        <td className="px-4 py-2 text-sm max-w-md truncate">{log.message}</td>
        <td className="px-4 py-2 text-xs text-on-surface-variant">
          {log.duration_ms ? `${log.duration_ms}ms` : "—"}
        </td>
      </tr>
      {expanded && hasDetails && (
        <tr className="bg-surface-2/10">
          <td colSpan={7} className="px-4 py-2">
            <div className="ml-6 space-y-2">
              <p className="text-xs text-on-surface-variant font-medium">{t("activity.log.details")}</p>
              <pre className="text-xs bg-surface-2 p-3 rounded overflow-x-auto">
                {JSON.stringify(JSON.parse(log.details!), null, 2)}
              </pre>
              {log.source_ip && (
                <p className="text-xs text-on-surface-variant">
                  {t("activity.log.source")}{" "}<code className="font-mono">{log.source_ip}</code>
                </p>
              )}
            </div>
          </td>
        </tr>
      )}
    </>
  );
}

// ─── Tab: Eventos de conexión ─────────────────────────────────────────────────

function StatTile({ label, value, tone, icon: Icon }: { label: string; value: number; tone: string; icon: LucideIcon }) {
  return (
    <div className="flex items-center gap-3 rounded-m3-xl border border-outline-variant bg-surface-1 px-4 py-3">
      <span className={cn("flex size-10 shrink-0 items-center justify-center rounded-m3-md bg-surface-2", tone)}>
        <Icon className="size-5" aria-hidden />
      </span>
      <span className="min-w-0">
        <span className="block text-[22px] font-extrabold leading-none text-on-surface">{value}</span>
        <span className="mt-1.5 block truncate text-xs font-semibold text-on-surface-variant">{label}</span>
      </span>
    </div>
  );
}

function ConnectionLogsTab() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [filterEventType, setFilterEventType] = useState<string>("all");
  const [filterSeverity,  setFilterSeverity]  = useState<string>("all");
  const [limit,           setLimit]           = useState(100);

  const { data: logs = [], isLoading } = useQuery({
    queryKey: ["connection-logs", filterEventType, filterSeverity, limit],
    queryFn: () => {
      const params: Record<string, unknown> = { limit };
      if (filterEventType !== "all") params.event_type = filterEventType;
      if (filterSeverity  !== "all") params.severity   = filterSeverity;
      return connectionLogsApi.list(params).then((r) => r.data);
    },
    refetchInterval: 15_000,
  });

  const { data: stats } = useQuery({
    queryKey: ["connection-stats"],
    queryFn: () => connectionLogsApi.stats().then((r) => r.data),
    refetchInterval: 30_000,
  });

  const sync = useMutation({
    mutationFn: () => connectionLogsApi.sync(),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["connection-logs"] });
      qc.invalidateQueries({ queryKey: ["connection-stats"] });
    },
  });

  const eventTypes = ["all", ...Object.keys(eventTypeLabelKeys)];
  const severities = ["all", "info", "warning", "error", "critical"];

  return (
    <div className="space-y-4">
      {/* Stats */}
      <div role="group" aria-label={t("activity.events.summary")} className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <StatTile label={t("activity.events.totalEvents")} value={stats?.total_events ?? 0} tone="text-on-surface" icon={Activity} />
        <StatTile label={t("activity.events.errors24h")} value={stats?.events_by_severity?.error ?? 0} tone="text-danger" icon={AlertCircle} />
        <StatTile label={t("activity.events.critical")} value={stats?.events_by_severity?.critical ?? 0} tone="text-danger" icon={XCircle} />
        <StatTile label={t("activity.events.devicesWithErrors")} value={stats?.peers_with_errors?.length ?? 0} tone="text-warning" icon={AlertTriangle} />
      </div>

      {/* Peers with Errors */}
      {stats?.peers_with_errors && stats.peers_with_errors.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle className="text-sm flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 text-orange-400" />
              {t("activity.events.peersWithErrors")}
            </CardTitle>
          </CardHeader>
          <CardContent className="p-0">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b bg-surface-2/40">
                  <th className="text-left px-4 py-2 font-medium">{t("activity.events.col.device")}</th>
                  <th className="text-left px-4 py-2 font-medium">{t("activity.events.col.errors")}</th>
                  <th className="text-left px-4 py-2 font-medium">{t("activity.events.col.lastError")}</th>
                  <th className="text-left px-4 py-2 font-medium">{t("activity.events.col.message")}</th>
                </tr>
              </thead>
              <tbody>
                {stats.peers_with_errors.map((peer) => (
                  <tr key={peer.peer_id} className="border-b last:border-0">
                    <td className="px-4 py-2 font-medium">{peer.peer_name}</td>
                    <td className="px-4 py-2">
                      <Badge variant="destructive">{peer.error_count}</Badge>
                    </td>
                    <td className="px-4 py-2 text-xs text-on-surface-variant">
                      {new Date(peer.last_error).toLocaleString()}
                    </td>
                    <td className="px-4 py-2 text-xs max-w-md truncate">{peer.last_message}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>
      )}

      {/* Filters */}
      <div className="flex items-center justify-between flex-wrap gap-2">
        <div className="flex items-center gap-3 flex-wrap">
          <Select value={filterEventType} onValueChange={setFilterEventType}>
            <SelectTrigger className="w-[180px]">
              <SelectValue placeholder={t("activity.events.eventTypePlaceholder")} />
            </SelectTrigger>
            <SelectContent>
              {eventTypes.map((type) => (
                <SelectItem key={type} value={type}>
                  {type === "all" ? t("activity.events.allTypes") : eventTypeLabelKeys[type] ? t(eventTypeLabelKeys[type]) : type}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select value={filterSeverity} onValueChange={setFilterSeverity}>
            <SelectTrigger className="w-[150px]">
              <SelectValue placeholder={t("activity.events.severityPlaceholder")} />
            </SelectTrigger>
            <SelectContent>
              {severities.map((sev) => (
                <SelectItem key={sev} value={sev}>
                  {sev === "all" ? t("activity.events.allSeverities") : severityConfig[sev] ? t(severityConfig[sev].labelKey) : sev}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select value={String(limit)} onValueChange={(v) => setLimit(Number(v))}>
            <SelectTrigger className="w-[120px]">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="50">{t("activity.events.limit", { n: 50 })}</SelectItem>
              <SelectItem value="100">{t("activity.events.limit", { n: 100 })}</SelectItem>
              <SelectItem value="250">{t("activity.events.limit", { n: 250 })}</SelectItem>
              <SelectItem value="500">{t("activity.events.limit", { n: 500 })}</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <Button
          size="sm"
          variant="outline"
          onClick={() => sync.mutate()}
          disabled={sync.isPending}
        >
          <RefreshCw className={`h-4 w-4 mr-2 ${sync.isPending ? "animate-spin" : ""}`} />
          {t("activity.events.sync")}
        </Button>
      </div>

      {/* Logs Table */}
      <Card>
        <CardHeader>
          <CardTitle className="text-sm">{t("activity.events.logTitle")}</CardTitle>
          <CardDescription>
            {t("activity.events.logCount", { count: logs.length })}
          </CardDescription>
        </CardHeader>
        <CardContent className="p-0">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b bg-surface-2/40">
                <th className="w-8 px-4 py-2" />
                <th className="text-left px-4 py-2 font-medium">{t("activity.events.col.date")}</th>
                <th className="text-left px-4 py-2 font-medium">{t("activity.events.col.event")}</th>
                <th className="text-left px-4 py-2 font-medium">{t("activity.events.col.severity")}</th>
                <th className="text-left px-4 py-2 font-medium">{t("activity.events.col.device")}</th>
                <th className="text-left px-4 py-2 font-medium">{t("activity.events.col.message")}</th>
                <th className="text-left px-4 py-2 font-medium">{t("activity.events.col.duration")}</th>
              </tr>
            </thead>
            <tbody>
              {isLoading ? (
                <tr><td colSpan={7} className="px-4 py-8 text-center text-on-surface-variant">{t("common.loading")}</td></tr>
              ) : logs.length === 0 ? (
                <tr><td colSpan={7} className="px-4 py-8 text-center text-on-surface-variant">{t("activity.events.empty")}</td></tr>
              ) : (
                logs.map((log) => <LogRow key={log.id} log={log} />)
              )}
            </tbody>
          </table>
        </CardContent>
      </Card>
    </div>
  );
}

// ─── Tab: Firewall Rules & Policies ──────────────────────────────────────────

function FirewallRulesTab({ logs }: { logs: ConnectionLog[] }) {
  const { t } = useTranslation();
  const firewallLogs = logs.filter(
    (l) =>
      l.event_type === "policy_compiled" ||
      l.event_type === "iptables_applied" ||
      l.event_type === "firewall_block"
  );

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle className="text-sm flex items-center gap-2">
            <Shield className="h-4 w-4" />
            {t("activity.firewall.title")}
          </CardTitle>
          <CardDescription>
            {t("activity.firewall.description")}
          </CardDescription>
        </CardHeader>
        <CardContent className="p-0">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b bg-surface-2/40">
                <th className="w-8 px-4 py-2" />
                <th className="text-left px-4 py-2 font-medium">{t("activity.firewall.col.status")}</th>
                <th className="text-left px-4 py-2 font-medium">{t("activity.firewall.col.type")}</th>
                <th className="text-left px-4 py-2 font-medium">{t("activity.firewall.col.source")}</th>
                <th className="text-left px-4 py-2 font-medium">{t("activity.firewall.col.destination")}</th>
                <th className="text-left px-4 py-2 font-medium">{t("activity.firewall.col.message")}</th>
                <th className="text-left px-4 py-2 font-medium">{t("activity.firewall.col.date")}</th>
              </tr>
            </thead>
            <tbody>
              {firewallLogs.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-4 py-8 text-center text-on-surface-variant">
                    {t("activity.firewall.empty")}
                  </td>
                </tr>
              ) : (
                firewallLogs.slice(0, 50).map((log) => {
                  const isBlocked =
                    log.severity === "warning" || log.event_type === "firewall_block";
                  const isOk = log.severity === "info" && log.event_type !== "firewall_block";
                  const details = log.details
                    ? (() => { try { return JSON.parse(log.details!); } catch { return null; } })()
                    : null;

                  return (
                    <tr key={log.id} className="border-b last:border-0 hover:bg-surface-2/20">
                      <td className="px-4 py-2">
                        {isBlocked ? (
                          <ShieldX className="h-4 w-4 text-red-500" />
                        ) : isOk ? (
                          <ShieldCheck className="h-4 w-4 text-green-500" />
                        ) : (
                          <Shield className="h-4 w-4 text-blue-400" />
                        )}
                      </td>
                      <td className="px-4 py-2">
                        <Badge
                          variant={isBlocked ? "destructive" : isOk ? "default" : "secondary"}
                          className="text-xs"
                        >
                          {isBlocked ? t("activity.firewall.blocked") : isOk ? t("activity.firewall.ok") : t("activity.firewall.info")}
                        </Badge>
                      </td>
                      <td className="px-4 py-2">
                        <Badge variant="outline" className="text-xs">
                          {eventTypeLabelKeys[log.event_type] ? t(eventTypeLabelKeys[log.event_type]) : log.event_type}
                        </Badge>
                      </td>
                      <td className="px-4 py-2 font-mono text-xs">
                        {details?.source || log.peer_ip || "—"}
                      </td>
                      <td className="px-4 py-2 font-mono text-xs">
                        {details?.destination || details?.dest || "—"}
                      </td>
                      <td className="px-4 py-2 text-sm max-w-xs truncate">
                        {log.message}
                      </td>
                      <td className="px-4 py-2 text-xs text-on-surface-variant whitespace-nowrap">
                        {new Date(log.timestamp).toLocaleString()}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </CardContent>
      </Card>
    </div>
  );
}

// ─── Tab: Sitio Routes ────────────────────────────────────────────────

function BranchOfficeRoutesTab() {
  const { t } = useTranslation();
  const { data: peers = [], isLoading } = useQuery({
    queryKey: ["peers", "branch_office"],
    queryFn: () => peersApi.list("branch_office").then((r) => r.data),
    refetchInterval: 30_000,
  });

  const branchPeers = (peers as Peer[]).filter(
    (p) => p.peer_type === "branch_office" && p.remote_subnets && p.remote_subnets.length > 0
  );

  return (
    <div className="space-y-4">
      {/* Summary */}
      <div className="grid grid-cols-2 md:grid-cols-3 gap-4">
        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between">
              <div>
                <p className="text-xs text-on-surface-variant">{t("activity.routes.sites")}</p>
                <p className="text-2xl font-bold">{branchPeers.length}</p>
              </div>
              <Router className="h-8 w-8 text-on-surface-variant" />
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between">
              <div>
                <p className="text-xs text-on-surface-variant">{t("activity.routes.totalSubnets")}</p>
                <p className="text-2xl font-bold">
                  {branchPeers.reduce((acc, p) => acc + p.remote_subnets.length, 0)}
                </p>
              </div>
              <Network className="h-8 w-8 text-on-surface-variant" />
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-4">
            <div className="flex items-center justify-between">
              <div>
                <p className="text-xs text-on-surface-variant">{t("activity.routes.activeOnline")}</p>
                <p className="text-2xl font-bold text-green-500">
                  {branchPeers.filter((p) => p.is_enabled && p.is_online).length}
                </p>
              </div>
              <CheckCircle2 className="h-8 w-8 text-green-500" />
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Routes table */}
      <Card>
        <CardHeader>
          <CardTitle className="text-sm flex items-center gap-2">
            <Globe className="h-4 w-4" />
            {t("activity.routes.title")}
          </CardTitle>
          <CardDescription>
            {t("activity.routes.description")}
          </CardDescription>
        </CardHeader>
        <CardContent className="p-0">
          {isLoading ? (
            <p className="px-6 py-8 text-center text-sm text-on-surface-variant">{t("common.loading")}</p>
          ) : branchPeers.length === 0 ? (
            <p className="px-6 py-8 text-center text-sm text-on-surface-variant">
              {t("activity.routes.empty")}
            </p>
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b bg-surface-2/40">
                  <th className="text-left px-4 py-2 font-medium">{t("activity.routes.col.site")}</th>
                  <th className="text-left px-4 py-2 font-medium">{t("activity.routes.col.vpnIp")}</th>
                  <th className="text-left px-4 py-2 font-medium">{t("activity.routes.col.status")}</th>
                  <th className="text-left px-4 py-2 font-medium">{t("activity.routes.col.remoteSubnets")}</th>
                  <th className="text-left px-4 py-2 font-medium">{t("activity.routes.col.device")}</th>
                </tr>
              </thead>
              <tbody>
                {branchPeers.map((peer) => (
                  <tr key={peer.id} className="border-b last:border-0 hover:bg-surface-2/20">
                    <td className="px-4 py-2">
                      <div className="flex items-center gap-2">
                        <Router className="h-4 w-4 text-on-surface-variant" />
                        <span className="font-medium">{peer.name}</span>
                        {!peer.is_enabled && (
                          <Badge variant="secondary" className="text-xs">{t("activity.routes.disabled")}</Badge>
                        )}
                      </div>
                    </td>
                    <td className="px-4 py-2 font-mono text-xs text-on-surface-variant">
                      {peer.assigned_ip.split("/")[0]}
                    </td>
                    <td className="px-4 py-2">
                      {peer.is_online ? (
                        <div className="flex items-center gap-1.5">
                          <span className="h-2 w-2 rounded-full bg-green-500 inline-block" />
                          <span className="text-xs text-green-500">{t("activity.routes.online")}</span>
                        </div>
                      ) : (
                        <div className="flex items-center gap-1.5">
                          <span className="h-2 w-2 rounded-full bg-on-surface-variant inline-block" />
                          <span className="text-xs text-on-surface-variant">{t("activity.routes.offline")}</span>
                        </div>
                      )}
                    </td>
                    <td className="px-4 py-2">
                      <div className="flex flex-wrap gap-1.5">
                        {peer.remote_subnets.map((subnet, i) => (
                          <Badge key={i} variant="outline" className="font-mono text-xs px-2 py-0.5">
                            {subnet}
                          </Badge>
                        ))}
                      </div>
                    </td>
                    <td className="px-4 py-2 text-xs text-on-surface-variant capitalize">
                      {peer.device_type ?? "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </CardContent>
      </Card>

      {/* Per-peer expanded detail cards */}
      {branchPeers.length > 0 && (
        <div className="grid gap-4 md:grid-cols-2">
          {branchPeers.map((peer) => (
            <Card key={peer.id}>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm flex items-center gap-2">
                  <Router className="h-4 w-4" />
                  {peer.name}
                  <Badge
                    variant={peer.is_online ? "default" : "secondary"}
                    className="text-xs ml-auto"
                  >
                    {peer.is_online ? t("activity.routes.online") : t("activity.routes.offline")}
                  </Badge>
                </CardTitle>
                <CardDescription className="font-mono text-xs">
                  {peer.assigned_ip.split("/")[0]}
                </CardDescription>
              </CardHeader>
              <CardContent className="pt-0">
                <p className="text-xs text-on-surface-variant mb-2">
                  {t("activity.routes.propagated")}
                </p>
                <div className="space-y-1">
                  {peer.remote_subnets.map((subnet, i) => (
                    <div
                      key={i}
                      className="flex items-center gap-2 rounded bg-surface-2/40 px-3 py-1.5"
                    >
                      <Network className="h-3.5 w-3.5 text-on-surface-variant shrink-0" />
                      <code className="text-xs font-mono">{subnet}</code>
                      <span className="ml-auto text-xs text-on-surface-variant">
                        {t("activity.routes.via", { ip: peer.assigned_ip.split("/")[0] })}
                      </span>
                    </div>
                  ))}
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}

// ─── Main Page ────────────────────────────────────────────────────────────────

export function LogsPage() {
  const { t } = useTranslation();
  const { data: allLogs = [] } = useQuery({
    queryKey: ["connection-logs-firewall"],
    queryFn: () => connectionLogsApi.list({ limit: 200 }).then((r) => r.data),
    refetchInterval: 20_000,
  });

  return (
    <div className="space-y-4">
      <Tabs defaultValue="events">
        <TabsList className="mb-2">
          <TabsTrigger value="events" className="flex items-center gap-1.5">
            <Activity className="h-3.5 w-3.5" />
            {t("activity.tabs.events")}
          </TabsTrigger>
          <TabsTrigger value="firewall" className="flex items-center gap-1.5">
            <Shield className="h-3.5 w-3.5" />
            {t("activity.tabs.firewall")}
          </TabsTrigger>
          <TabsTrigger value="routes" className="flex items-center gap-1.5">
            <Network className="h-3.5 w-3.5" />
            {t("activity.tabs.routes")}
          </TabsTrigger>
          <TabsTrigger value="flows" className="flex items-center gap-1.5">
            <ArrowLeftRight className="h-3.5 w-3.5" />
            {t("flows.tab")}
          </TabsTrigger>
          <TabsTrigger value="audit" className="flex items-center gap-1.5">
            <History className="h-3.5 w-3.5" />
            {t("alerts.audit.tab")}
          </TabsTrigger>
        </TabsList>

        <TabsContent value="events">
          <ConnectionLogsTab />
        </TabsContent>

        <TabsContent value="firewall">
          <FirewallRulesTab logs={allLogs} />
        </TabsContent>

        <TabsContent value="routes">
          <BranchOfficeRoutesTab />
        </TabsContent>

        <TabsContent value="flows">
          <FlowsTab />
        </TabsContent>

        <TabsContent value="audit">
          <AuditTab />
        </TabsContent>
      </Tabs>
    </div>
  );
}
