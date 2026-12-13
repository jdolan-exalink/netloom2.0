import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { dashboardApi } from "@/api/dashboard";
import { topologyApi } from "@/api/topology";
import { cn, formatBytes } from "@/lib/utils";
import type { Peer } from "@/types/peer";

/** How the device is reaching the network right now: hub endpoint, traffic, and mesh paths. */
export function DeviceConnection({ peer }: { peer: Peer }) {
  const { t } = useTranslation();
  // Same query keys as the Devices page and the map: no extra requests when those are open.
  const { data: statuses = [] } = useQuery({
    queryKey: ["peers-status"],
    queryFn: () => dashboardApi.peersStatus().then((r) => r.data),
    refetchInterval: 15_000,
  });
  const { data: topo } = useQuery({
    queryKey: ["topology"],
    queryFn: () => topologyApi.get().then((r) => r.data),
    refetchInterval: 30_000,
  });
  const st = statuses.find((s) => s.id === peer.id);
  const names = new Map((topo?.devices ?? []).map((d) => [d.id, d.name]));
  const paths = (topo?.mesh?.enabled ? topo.mesh.links : [])
    .filter((l) => l.a === peer.id || l.b === peer.id)
    .map((l) => ({ other: l.a === peer.id ? l.b : l.a, state: l.state }))
    .sort((x, y) => (names.get(x.other) ?? "").localeCompare(names.get(y.other) ?? ""));

  return (
    <section aria-labelledby={`conn-${peer.id}`}>
      <h3 id={`conn-${peer.id}`} className="text-sm font-bold text-on-surface">{t("devices.connection.title")}</h3>
      <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-2 text-sm sm:grid-cols-3">
        <div>
          <dt className="text-[11px] font-bold text-muted-fg">{t("devices.connection.endpoint")}</dt>
          <dd className="font-mono text-xs text-on-surface">{st?.endpoint ?? "—"}</dd>
        </div>
        <div>
          <dt className="text-[11px] font-bold text-muted-fg">{t("devices.connection.received")}</dt>
          <dd className="text-on-surface">{st ? formatBytes(st.rx_bytes) : "—"}</dd>
        </div>
        <div>
          <dt className="text-[11px] font-bold text-muted-fg">{t("devices.connection.sent")}</dt>
          <dd className="text-on-surface">{st ? formatBytes(st.tx_bytes) : "—"}</dd>
        </div>
      </dl>
      {topo?.mesh?.enabled && (
        <div className="mt-3">
          <h4 className="text-[11px] font-bold text-muted-fg">{t("devices.connection.paths")}</h4>
          {paths.length === 0 ? (
            <p className="mt-1 text-xs text-on-surface-variant">{t("devices.connection.noPaths")}</p>
          ) : (
            <ul className="mt-1.5 flex flex-col gap-1">
              {paths.map((p) => (
                <li key={p.other} className="flex items-center justify-between gap-2 text-sm">
                  <span className="truncate text-on-surface">{names.get(p.other) ?? `#${p.other}`}</span>
                  <span
                    className={cn(
                      "rounded-full px-2.5 py-0.5 text-xs font-bold",
                      p.state === "direct" ? "bg-success/15 text-success" : "bg-surface-2 text-on-surface-variant",
                    )}
                  >
                    {t(`devices.connection.${p.state}`)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}
