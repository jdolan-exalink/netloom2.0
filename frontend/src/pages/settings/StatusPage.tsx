import { useState, useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { systemApi } from "@/api/system";
import { cn } from "@/lib/utils";
import { Cpu, HardDrive, MemoryStick } from "lucide-react";
import { formatUptime, DonutGauge, Sparkline } from "./shared";

// ─── System status ────────────────────────────────────────────────────────────

export function StatusPage() {
  const { t } = useTranslation();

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

  const wgUp = health?.wg_interface === "up";
  const dbOk = health?.db === "ok";

  return (
    <div className="pb-16 space-y-6">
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
    </div>
  );
}
