import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import type { MapNode } from "@/lib/topologyLayout";
import { cn } from "@/lib/utils";
import type { Topology } from "@/types/topology";

const BADGE = {
  up: "bg-success/15 text-success",
  down: "bg-surface-2 text-on-surface-variant",
  pending: "bg-warning/15 text-warning",
  off: "bg-surface-2 text-on-surface-variant",
} as const;

interface Item {
  a: string;
  b: string;
}

export function MapDetail({ node, topo }: { node: MapNode | null; topo: Topology }) {
  const { t } = useTranslation();
  const net = new Map(topo.networks.map((n) => [n.id, n]));
  const groupName = new Map(topo.groups.map((g) => [g.id, g.name]));

  let kind = t("map.detail.server");
  let title = "NetLoom";
  let facts: Item[] = [];
  let listTitle = "";
  let items: Item[] = [];
  let why = "";
  let deviceId: number | null = null;

  if (!node || node.type === "server") {
    const online = topo.devices.filter((d) => d.online).length;
    facts = [
      { a: t("map.detail.endpoint"), b: topo.server.endpoint },
      { a: t("map.detail.devices"), b: `${online}/${topo.devices.length}` },
    ];
    why = t("map.subtitle");
  } else if (node.type === "device") {
    const d = topo.devices.find((x) => x.id === node.data.refId)!;
    deviceId = d.id;
    kind = t("map.detail.device");
    title = d.name;
    facts = [
      { a: t("devices.col.ip"), b: d.assigned_ip.split("/")[0] },
      { a: t("devices.col.groups"), b: d.group_ids.map((g) => groupName.get(g)).join(", ") || "—" },
    ];
    listTitle = t("map.detail.reaches");
    items = d.reach.map((id) => ({ a: net.get(id)?.name ?? `#${id}`, b: net.get(id)?.subnet ?? "" }));
    const reasons = d.group_ids.map((g) => t("map.detail.viaGroup", { name: groupName.get(g) })).join(", ");
    why = topo.server.firewall_enabled ? (reasons ? t("map.detail.via", { reasons }) : t("map.detail.nothing")) : t("map.firewallOffBanner");
  } else if (node.type === "site" || node.type === "lan") {
    const nets = node.type === "lan" ? [net.get(node.data.refId!)!] : topo.networks.filter((n) => n.site_id === node.data.refId);
    kind = node.type === "lan" ? t("map.detail.lan") : t("map.detail.site");
    title = node.data.label;
    facts = nets.map((n) => ({ a: n.name, b: n.subnet }));
    listTitle = t("map.detail.whoEnters");
    const ids = new Set(nets.map((n) => n.id));
    items = topo.groups
      .filter((g) => g.reach.some((r) => ids.has(r)))
      .map((g) => ({ a: t("map.detail.viaGroup", { name: g.name }), b: `${g.device_ids.length}` }));
    why = items.length ? "" : t("map.detail.nothing");
  } else {
    kind = t("map.detail.group");
    title = node.data.label;
    facts = [{ a: t("map.detail.devices"), b: node.data.sub }];
  }

  const state = node?.data.state ?? "up";

  return (
    <section
      aria-label={t("map.detail.label", { name: title })}
      className="flex flex-col gap-4 rounded-m3-xl border border-outline-variant bg-surface-1 p-5"
    >
      <div>
        <div className="text-[10px] font-bold uppercase tracking-[0.14em] text-muted-fg">{kind}</div>
        <h2 className="mt-1.5 text-[22px] font-extrabold text-on-surface">{title}</h2>
        <span className={cn("mt-2 inline-flex rounded-full px-3 py-1 text-xs font-bold", BADGE[state])}>{t(`map.detail.state.${state}`)}</span>
      </div>
      {facts.length > 0 && (
        <dl className="grid grid-cols-2 gap-3 text-sm">
          {facts.map((f) => (
            <div key={f.a} className="min-w-0">
              <dt className="text-xs font-semibold text-muted-fg">{f.a}</dt>
              <dd className="mt-0.5 truncate font-mono text-[13px] font-semibold text-on-surface">{f.b}</dd>
            </div>
          ))}
        </dl>
      )}
      {listTitle && (
        <div>
          <h3 className="mb-2 text-sm font-bold text-on-surface">{listTitle}</h3>
          <ul className="flex flex-col gap-1.5">
            {items.map((it) => (
              <li key={it.a} className="flex justify-between gap-2 rounded-m3-md bg-surface-2 px-3 py-2.5 text-[13px]">
                <span className="font-semibold text-on-surface">{it.a}</span>
                <span className="font-mono text-xs text-on-surface-variant">{it.b}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {why && <p className="rounded-m3-md bg-secondary-container px-3.5 py-3 text-[13px] leading-relaxed text-on-secondary-container">{why}</p>}
      <div className="mt-auto flex flex-wrap gap-2">
        {deviceId !== null && (
          <Link to={`/peers?id=${deviceId}`} className="inline-flex min-h-11 items-center rounded-full bg-primary px-5 text-sm font-extrabold text-on-primary">
            {t("map.detail.open")}
          </Link>
        )}
        <Link to="/policies" className="inline-flex min-h-11 items-center rounded-full border border-outline px-5 text-sm font-bold text-on-surface">
          {t("map.detail.access")}
        </Link>
      </div>
    </section>
  );
}
