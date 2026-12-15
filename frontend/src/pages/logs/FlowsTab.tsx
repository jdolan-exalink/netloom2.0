import { useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { parseServerDate } from "@/api/alerts";
import { flowLogsApi, type FlowFilters, type FlowLog } from "@/api/flow-logs";
import { peersApi } from "@/api/peers";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { useAuth } from "@/contexts/AuthContext";
import { isSuperadmin } from "@/lib/roles";

const PAGE = 100;
const PROTOCOLS = ["tcp", "udp", "icmp"];

export function formatBytes(n: number | null | undefined): string {
  if (n === null || n === undefined) return "—";
  if (n < 1024) return `${n} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let value = n / 1024;
  let i = 0;
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024;
    i++;
  }
  return `${value.toFixed(1)} ${units[i]}`;
}

function useDuration() {
  const { t } = useTranslation();
  return (row: FlowLog): string => {
    if (!row.ended_at) return t("flows.open");
    if (!row.started_at) return "—";
    const secs = Math.max(0, (parseServerDate(row.ended_at).getTime() - parseServerDate(row.started_at).getTime()) / 1000);
    if (secs < 60) return t("flows.seconds", { n: Math.round(secs) });
    if (secs < 3600) return t("flows.minutes", { n: Math.round(secs / 60) });
    return t("flows.hours", { n: Math.round(secs / 360) / 10 });
  };
}

/** datetime-local value (local time) → ISO in UTC for the API. */
function toIso(local: string): string | undefined {
  if (!local) return undefined;
  const date = new Date(local);
  return Number.isNaN(date.getTime()) ? undefined : date.toISOString();
}

const fieldClass =
  "h-9 rounded-m3-sm border border-outline-variant bg-surface px-2 text-sm text-on-surface";

export function FlowsTab() {
  const { t } = useTranslation();
  const { user } = useAuth();
  const superadmin = isSuperadmin(user);
  const duration = useDuration();
  const [peerId, setPeerId] = useState("");
  const [dst, setDst] = useState("");
  const [port, setPort] = useState("");
  const [protocol, setProtocol] = useState("");
  const [since, setSince] = useState("");
  const [until, setUntil] = useState("");
  const [limit, setLimit] = useState(PAGE);

  const portNumber = Number(port);
  const filters: FlowFilters = {
    ...(peerId ? { peer_id: Number(peerId) } : {}),
    ...(dst.trim() ? { dst: dst.trim() } : {}),
    ...(port && Number.isInteger(portNumber) && portNumber >= 0 && portNumber <= 65535 ? { dst_port: portNumber } : {}),
    ...(protocol ? { protocol } : {}),
    ...(toIso(since) ? { since: toIso(since) } : {}),
    ...(toIso(until) ? { until: toIso(until) } : {}),
  };

  const { data: rows = [], isLoading } = useQuery({
    queryKey: ["flow-logs", filters, limit],
    queryFn: () => flowLogsApi.list({ ...filters, limit }).then((r) => r.data),
    refetchInterval: 15_000,
  });
  const { data: peers = [] } = useQuery({
    queryKey: ["peers"],
    queryFn: () => peersApi.list().then((r) => r.data),
  });
  const { data: settings } = useQuery({
    queryKey: ["flow-log-settings"],
    queryFn: () => flowLogsApi.getSettings().then((r) => r.data),
    enabled: superadmin,
  });

  const exportCsv = async () => {
    const res = await flowLogsApi.exportCsv(filters);
    const url = URL.createObjectURL(res.data);
    const a = document.createElement("a");
    a.href = url;
    a.download = "flujos.csv";
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="space-y-4">
      {superadmin && settings && !settings.enabled && (
        <div className="rounded-m3-lg border border-warning/40 bg-warning/10 p-3 text-sm text-on-surface">
          {t("flows.offSuperadmin")}
        </div>
      )}

      <div className="flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1 text-xs text-on-surface-variant">
          {t("flows.filters.device")}
          <select className={fieldClass} value={peerId} onChange={(e) => { setPeerId(e.target.value); setLimit(PAGE); }}>
            <option value="">{t("flows.filters.anyDevice")}</option>
            {peers.map((p) => (
              <option key={p.id} value={p.id}>{p.name}</option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs text-on-surface-variant">
          {t("flows.filters.dst")}
          <Input className="w-40" placeholder={t("flows.filters.dstPlaceholder")} value={dst}
            onChange={(e) => { setDst(e.target.value); setLimit(PAGE); }} />
        </label>
        <label className="flex flex-col gap-1 text-xs text-on-surface-variant">
          {t("flows.filters.port")}
          <Input className="w-24" inputMode="numeric" value={port}
            onChange={(e) => { setPort(e.target.value.replace(/\D/g, "")); setLimit(PAGE); }} />
        </label>
        <label className="flex flex-col gap-1 text-xs text-on-surface-variant">
          {t("flows.filters.protocol")}
          <select className={fieldClass} value={protocol} onChange={(e) => { setProtocol(e.target.value); setLimit(PAGE); }}>
            <option value="">{t("flows.filters.anyProtocol")}</option>
            {PROTOCOLS.map((p) => (
              <option key={p} value={p}>{p.toUpperCase()}</option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs text-on-surface-variant">
          {t("flows.filters.since")}
          <Input type="datetime-local" className="w-52" value={since} onChange={(e) => { setSince(e.target.value); setLimit(PAGE); }} />
        </label>
        <label className="flex flex-col gap-1 text-xs text-on-surface-variant">
          {t("flows.filters.until")}
          <Input type="datetime-local" className="w-52" value={until} onChange={(e) => { setUntil(e.target.value); setLimit(PAGE); }} />
        </label>
        <Button variant="outline" size="sm" className="ml-auto" onClick={() => void exportCsv()}>
          <Download className="mr-1.5 h-4 w-4" />
          {t("flows.export")}
        </Button>
      </div>

      <Card>
        <CardContent className="overflow-x-auto p-0">
          {!isLoading && rows.length === 0 ? (
            <p className="p-6 text-center text-sm text-on-surface-variant">{t("flows.empty")}</p>
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b bg-surface-2/40 text-left text-xs text-on-surface-variant">
                  <th className="px-3 py-2">{t("flows.cols.start")}</th>
                  <th className="px-3 py-2">{t("flows.cols.device")}</th>
                  <th className="px-3 py-2">{t("flows.cols.protocol")}</th>
                  <th className="px-3 py-2">{t("flows.cols.destination")}</th>
                  <th className="px-3 py-2">{t("flows.cols.duration")}</th>
                  <th className="px-3 py-2 text-right">{t("flows.cols.sent")}</th>
                  <th className="px-3 py-2 text-right">{t("flows.cols.received")}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.id} className="border-b last:border-0">
                    <td className="whitespace-nowrap px-3 py-2 text-on-surface-variant">
                      {row.started_at ? parseServerDate(row.started_at).toLocaleString() : t("flows.unknownStart")}
                    </td>
                    <td className="px-3 py-2">{row.peer_name ?? "—"}</td>
                    <td className="px-3 py-2 uppercase">{row.protocol}</td>
                    <td className="px-3 py-2 font-mono text-xs">
                      {row.dst_port !== null ? `${row.dst_ip}:${row.dst_port}` : row.dst_ip}
                    </td>
                    <td className="px-3 py-2">{duration(row)}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{formatBytes(row.bytes_out)}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{formatBytes(row.bytes_in)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </CardContent>
      </Card>

      {rows.length >= limit && (
        <div className="flex justify-center">
          <Button variant="outline" size="sm" onClick={() => setLimit((n) => Math.min(n + PAGE, 500))} disabled={limit >= 500}>
            {t("flows.more")}
          </Button>
        </div>
      )}

      <p className="text-xs text-on-surface-variant">{t("flows.meshNote")}</p>
    </div>
  );
}
