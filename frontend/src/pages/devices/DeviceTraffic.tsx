import { useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { peersApi } from "@/api/peers";
import { formatAgo } from "@/lib/deviceState";
import { cn, formatBytes } from "@/lib/utils";
import type { MetricBucket, MetricsRange, Peer, PeerMetrics } from "@/types/peer";

const RANGES: MetricsRange[] = ["1h", "24h", "7d", "30d"];

/** The browser's IANA zone: the server aligns 6 h and day buckets to it, so bars sit on the right day. */
function browserZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

/** Bucket label: time of day for short ranges, the date beyond a day. */
function bucketLabel(ts: string, range: MetricsRange, lang: string): string {
  const d = new Date(ts);
  if (range === "1h" || range === "24h") return d.toLocaleTimeString(lang, { hour: "2-digit", minute: "2-digit" });
  if (range === "7d") return d.toLocaleString(lang, { day: "2-digit", month: "2-digit", hour: "2-digit" });
  return d.toLocaleDateString(lang, { day: "2-digit", month: "2-digit" });
}

const pct = (ratio: number) => `${Math.round(ratio * 100)} %`;

/** Seconds since the device was last connected: live handshake (device list or the metrics call) or
 *  stored history, the newest; null = never. */
function lastConnectionAgo(peer: Peer, data: PeerMetrics | undefined, now: number): number | null {
  const candidates: number[] = [];
  for (const hs of [peer.last_handshake, data?.last_handshake ?? 0]) if (hs > 0) candidates.push(hs * 1000);
  if (data?.last_connected_at) candidates.push(Date.parse(data.last_connected_at));
  if (candidates.length === 0) return null;
  return Math.max(0, Math.round((now - Math.max(...candidates)) / 1000));
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-m3-md bg-surface-2 p-2.5">
      <div className="text-[11px] font-bold text-muted-fg">{label}</div>
      <div className="mt-0.5 text-sm font-extrabold text-on-surface">{value}</div>
    </div>
  );
}

/** Per-device traffic history: upload/download over time, connected periods, totals and last connection. */
export function DeviceTraffic({ peer, now }: { peer: Peer; now: number }) {
  const { t, i18n } = useTranslation();
  const [range, setRange] = useState<MetricsRange>("24h");
  const [tz] = useState(browserZone);
  const q = useQuery({
    queryKey: ["peer-metrics", peer.id, range, tz],
    queryFn: () => peersApi.getMetrics(peer.id, range, tz).then((r) => r.data),
    refetchInterval: 60_000,
    placeholderData: keepPreviousData,
  });
  const data = q.data;
  const empty = !!data && data.totals.rx === 0 && data.totals.tx === 0 && data.totals.connected_ratio === null;
  const ago = peer.is_online ? 0 : lastConnectionAgo(peer, data, now);
  const lastConnection = peer.is_online ? t("deviceTraffic.now") : ago === null ? t("deviceTraffic.never") : formatAgo(ago, t);
  const chart = (data?.buckets ?? []).map((b) => ({ ...b, label: bucketLabel(b.ts, range, i18n.language) }));

  return (
    <section aria-label={t("deviceTraffic.title")} className="rounded-m3-md border border-outline-variant bg-surface p-3.5">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="text-sm font-bold text-on-surface">{t("deviceTraffic.title")}</h3>
          <p className="mt-0.5 text-xs text-muted-fg">{t("deviceTraffic.hint")}</p>
        </div>
        <div role="group" aria-label={t("deviceTraffic.range.label")} className="flex gap-1 rounded-full bg-surface-2 p-1">
          {RANGES.map((r) => (
            <button
              key={r}
              type="button"
              aria-pressed={range === r}
              onClick={() => setRange(r)}
              className={cn(
                "min-h-8 rounded-full px-3 text-xs font-semibold transition-colors focus-visible:ring-2 focus-visible:ring-primary focus-visible:outline-none",
                range === r ? "bg-primary text-on-primary" : "text-on-surface-variant hover:bg-surface-1",
              )}
            >
              {t(`deviceTraffic.range.${r}`)}
            </button>
          ))}
        </div>
      </div>

      <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Stat label={t("deviceTraffic.upload")} value={data ? formatBytes(data.totals.rx) : "—"} />
        <Stat label={t("deviceTraffic.download")} value={data ? formatBytes(data.totals.tx) : "—"} />
        <Stat
          label={t("deviceTraffic.connectedShare")}
          value={data?.totals.connected_ratio != null ? pct(data.totals.connected_ratio) : "—"}
        />
        <Stat label={t("deviceTraffic.lastConnection")} value={lastConnection} />
      </div>

      <div className="mt-3">
        {q.isError ? (
          <p role="alert" className="text-sm text-danger">{t("deviceTraffic.error")}</p>
        ) : !data ? (
          <p className="text-sm text-muted-fg">{t("deviceTraffic.loading")}</p>
        ) : empty ? (
          <p className="rounded-m3-md bg-surface-2 p-3 text-sm text-on-surface-variant">{t("deviceTraffic.noData")}</p>
        ) : (
          <>
            <div aria-label={t("deviceTraffic.chartLabel")} role="figure">
              <ResponsiveContainer width="100%" height={140}>
                <AreaChart data={chart} margin={{ top: 4, right: 0, left: 0, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--md-outline-variant)" vertical={false} />
                  <XAxis
                    dataKey="label"
                    tick={{ fontSize: 9, fill: "var(--md-muted)" }}
                    tickLine={false}
                    axisLine={false}
                    interval="preserveStartEnd"
                    minTickGap={24}
                  />
                  <YAxis
                    tick={{ fontSize: 9, fill: "var(--md-muted)" }}
                    tickLine={false}
                    axisLine={false}
                    width={56}
                    tickFormatter={(v: number) => formatBytes(v)}
                  />
                  <Tooltip formatter={(v) => formatBytes(Number(v))} labelClassName="text-xs" />
                  <Area
                    type="monotone"
                    dataKey="rx"
                    name={t("deviceTraffic.upload")}
                    stroke="var(--md-primary)"
                    fill="var(--md-primary)"
                    fillOpacity={0.15}
                    strokeWidth={2}
                    dot={false}
                    isAnimationActive={false}
                  />
                  <Area
                    type="monotone"
                    dataKey="tx"
                    name={t("deviceTraffic.download")}
                    stroke="var(--md-success)"
                    fill="var(--md-success)"
                    fillOpacity={0.15}
                    strokeWidth={2}
                    dot={false}
                    isAnimationActive={false}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
            <ConnectedStrip buckets={chart} />
          </>
        )}
      </div>
    </section>
  );
}

/** One block per bucket: green as connected as the bucket was, grey without data. */
function ConnectedStrip({ buckets }: { buckets: (MetricBucket & { label: string })[] }) {
  const { t } = useTranslation();
  return (
    <div className="mt-2">
      <div className="mb-1 text-[11px] font-bold text-muted-fg">{t("deviceTraffic.connectedStrip")}</div>
      <div role="img" aria-label={t("deviceTraffic.connectedStrip")} className="flex h-3 gap-px overflow-hidden rounded-full">
        {buckets.map((b) => {
          const r = b.connected_ratio;
          return (
            <span
              key={b.ts}
              title={
                r === null
                  ? t("deviceTraffic.bucketNoData", { time: b.label })
                  : t("deviceTraffic.bucketConnected", { time: b.label, pct: Math.round(r * 100) })
              }
              className={cn("h-full flex-1", r === null ? "bg-surface-2" : r === 0 ? "bg-outline-variant/40" : "bg-success")}
              style={r ? { opacity: Math.max(0.25, r) } : undefined}
            />
          );
        })}
      </div>
    </div>
  );
}
