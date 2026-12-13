import { useQuery } from "@tanstack/react-query";
import { Plus, ShieldAlert } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { topologyApi } from "@/api/topology";
import { buildGraph, layoutGraph, type MapGraph, type MapNode } from "@/lib/topologyLayout";
import { cn } from "@/lib/utils";
import { DashboardPage } from "@/pages/DashboardPage";
import { SetupChecklist } from "@/components/home/SetupChecklist";
import { MapCanvas } from "./MapCanvas";
import { MapDetail } from "./MapDetail";

const COLLAPSE_OVER = 150;

function Card({ label, children, tone }: { label: string; children: React.ReactNode; tone?: string }) {
  return (
    <div className={cn("rounded-m3-lg border border-outline-variant bg-surface-1 px-4 py-3.5", tone)}>
      <div className="text-xs font-semibold text-on-surface-variant">{label}</div>
      <div className="mt-1 text-[26px] font-extrabold text-on-surface">{children}</div>
    </div>
  );
}

export function MapPage() {
  const [trafficOpen, setTrafficOpen] = useState(false);
  const { t } = useTranslation();
  const [group, setGroup] = useState<number | null>(null);
  const [selected, setSelected] = useState<MapNode | null>(null);
  const [graph, setGraph] = useState<MapGraph | null>(null);

  const { data: topo, isError } = useQuery({
    queryKey: ["topology"],
    queryFn: () => topologyApi.get().then((r) => r.data),
    // The topology runs the policy compiler per device: poll gently.
    refetchInterval: 30_000,
  });

  const raw = useMemo(() => (topo ? buildGraph(topo, { group, collapseOver: COLLAPSE_OVER }) : null), [topo, group]);

  useEffect(() => {
    if (!raw) return;
    let live = true;
    layoutGraph(raw).then((g) => live && setGraph(g));
    return () => {
      live = false;
    };
  }, [raw]);

  if (isError) return <p className="text-sm text-danger">{t("map.error")}</p>;
  if (!topo) return <p className="text-sm text-on-surface-variant">{t("map.loading")}</p>;

  const online = topo.devices.filter((d) => d.online).length;
  const sitesOnline = topo.sites.filter((s) => s.online).length;
  const pending = topo.devices.filter((d) => d.config_state !== "applied").length;
  const empty = topo.devices.length === 0 && topo.sites.length === 0;

  return (
    <div className="flex flex-col gap-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-[26px] font-extrabold tracking-tight text-on-surface">{t("map.title")}</h1>
          <p className="mt-1.5 max-w-2xl text-sm text-on-surface-variant">{t("map.subtitle")}</p>
        </div>
        <Link to="/peers" className="inline-flex min-h-11 items-center gap-2 rounded-full bg-primary px-5 text-sm font-extrabold text-on-primary">
          <Plus className="size-4" aria-hidden />
          {t("map.addDevice")}
        </Link>
      </header>

      <SetupChecklist />

      <section aria-label={t("map.summary")} className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Card label={t("map.devicesOnline")}>
          {online}
          <span className="text-sm font-semibold text-muted-fg">/ {topo.devices.length}</span>
        </Card>
        <Card label={t("map.sitesOnline")}>
          {sitesOnline}
          <span className="text-sm font-semibold text-muted-fg">/ {topo.sites.length}</span>
        </Card>
        <Card label={t("map.pending")} tone={pending ? "border-warning/40" : undefined}>
          <span className={pending ? "text-warning" : undefined}>{pending}</span>
        </Card>
        <Card label={t("map.firewall")} tone={topo.server.firewall_enabled ? undefined : "border-warning/40"}>
          <span className={topo.server.firewall_enabled ? "text-success" : "text-warning"}>
            {topo.server.firewall_enabled ? t("map.firewallOn") : t("map.firewallOff")}
          </span>
        </Card>
      </section>

      {!topo.server.firewall_enabled && (
        <p role="status" className="flex items-start gap-2.5 rounded-m3-lg border border-warning/40 bg-warning/10 px-4 py-3 text-sm text-on-surface">
          <ShieldAlert className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden />
          {t("map.firewallOffBanner")}
        </p>
      )}

      {topo.groups.length > 0 && (
        <div role="group" aria-label={t("map.groupsLabel")} className="flex flex-wrap items-center gap-2">
          <span className="mr-1 text-[13px] text-on-surface-variant">{t("map.groupsLabel")}</span>
          {[null, ...topo.groups.map((g) => g.id)].map((id) => {
            const g = topo.groups.find((x) => x.id === id);
            const active = id === group;
            return (
              <button
                key={id ?? "all"}
                type="button"
                aria-pressed={active}
                onClick={() => setGroup(id)}
                className={cn(
                  "flex min-h-11 items-center gap-2 rounded-full border px-4 text-sm font-semibold",
                  active ? "border-primary-container bg-primary-container text-on-primary-container" : "border-outline-variant bg-surface-1 text-on-surface-variant",
                )}
              >
                {g ? g.name : t("map.allGroups")}
                <span className="font-mono text-xs opacity-80">{g ? g.device_ids.length : topo.devices.length}</span>
              </button>
            );
          })}
        </div>
      )}

      <div className="flex flex-wrap items-stretch gap-4">
        <section className="relative h-[560px] min-w-0 flex-[999_1_560px] overflow-hidden rounded-m3-xl border border-outline-variant bg-surface-dim">
          {graph && <MapCanvas nodes={graph.nodes} edges={graph.edges} onSelect={setSelected} />}
          {empty && (
            <p className="absolute inset-x-6 bottom-6 rounded-m3-lg bg-surface-1 px-4 py-3 text-center text-sm text-on-surface-variant">{t("map.empty")}</p>
          )}
        </section>
        <div className="min-w-0 flex-[1_1_300px] lg:max-w-[380px]">
          <MapDetail node={selected} topo={topo} />
        </div>
      </div>

      {topo.mesh?.enabled && (
        <p className="-mt-2 text-xs text-on-surface-variant">
          {t("map.meshOn")} · {topo.mesh.links.filter((l) => l.state === "direct").length} {t("map.meshDirect").toLowerCase()} ·{" "}
          {topo.mesh.links.filter((l) => l.state === "relayed").length} {t("map.meshRelayed").toLowerCase()}
        </p>
      )}

      <details
        className="rounded-m3-xl border border-outline-variant bg-surface-1 p-4"
        onToggle={(e) => setTrafficOpen((e.currentTarget as HTMLDetailsElement).open)}
      >
        <summary className="min-h-11 cursor-pointer content-center text-sm font-bold text-on-surface">{t("map.traffic")}</summary>
        {/* Mounted only while open: the dashboard polls every few seconds. */}
        {trafficOpen && (
          <div className="mt-4">
            <DashboardPage />
          </div>
        )}
      </details>
    </div>
  );
}
