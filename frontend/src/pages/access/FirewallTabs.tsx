import { useQuery } from "@tanstack/react-query";
import { ShieldAlert, ShieldCheck } from "lucide-react";
import { useTranslation } from "react-i18next";
import { NavLink } from "react-router-dom";
import { accessApi } from "@/api/access";
import { cn } from "@/lib/utils";

const TABS = [
  { to: "/access", key: "matrix" },
  { to: "/policies", key: "rules" },
  { to: "/ip-groups", key: "resources" },
] as const;

/** One Firewall section: the same tabs and the same "where is this enforced" line on every page. */
export function FirewallTabs() {
  const { t } = useTranslation();
  const { data: e } = useQuery({
    queryKey: ["access-enforcement"],
    queryFn: () => accessApi.enforcement().then((r) => r.data),
    refetchInterval: 60_000,
  });

  let summary: string | null = null;
  if (e) {
    if (!e.firewall_enabled) summary = t("firewall.enforcement.off");
    else if (!e.mesh_enabled || e.mesh_agents === 0) summary = t("firewall.enforcement.hubOnly");
    else
      summary = t("firewall.enforcement.hubAndMesh", { n: e.filtering_agents, total: e.mesh_agents });
  }
  const warn = !!e && (!e.firewall_enabled || (e.mesh_enabled && e.filtering_agents < e.mesh_agents));

  return (
    <div className="flex flex-col gap-3">
      <nav aria-label={t("firewall.tabsLabel")} className="flex flex-wrap gap-1 rounded-full border border-outline-variant bg-surface-1 p-1 self-start">
        {TABS.map((tab) => (
          <NavLink
            key={tab.to}
            to={tab.to}
            className={({ isActive }) =>
              cn(
                "flex min-h-10 items-center rounded-full px-4 text-sm font-semibold transition-colors",
                isActive ? "bg-primary text-on-primary" : "text-on-surface-variant hover:bg-surface-2",
              )
            }
          >
            {t(`firewall.tabs.${tab.key}`)}
          </NavLink>
        ))}
      </nav>
      {summary && (
        <p
          role="status"
          className={cn(
            "flex items-start gap-2 rounded-m3-md border px-4 py-2.5 text-sm",
            warn ? "border-warning/40 bg-warning/10 text-on-surface" : "border-outline-variant bg-surface-1 text-on-surface-variant",
          )}
        >
          {warn ? <ShieldAlert className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden /> : <ShieldCheck className="mt-0.5 size-4 shrink-0 text-success" aria-hidden />}
          <span>{summary}</span>
        </p>
      )}
    </div>
  );
}
