import { useQuery } from "@tanstack/react-query";
import { ExternalLink } from "lucide-react";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { eventExportApi } from "@/api/event-export";
import { scimApi } from "@/api/scim";
import { systemApi } from "@/api/system";
import { tokensApi } from "@/api/tokens";
import { cn } from "@/lib/utils";
import { DeviceIntegrations } from "@/pages/settings/DeviceIntegrations";

type State = "on" | "off" | "error" | "unknown";

const TERRAFORM_DOCS = "https://github.com/jdolan-exalink/netloom2.0/blob/main/docs/TERRAFORM.md";

/** Reads one yes/no fact for a card; a failed request shows "Sin datos" instead of breaking the page. */
function useFlag(key: string, fetch: () => Promise<boolean>): State | undefined {
  const q = useQuery({ queryKey: ["integrations-state", key], queryFn: fetch, retry: false });
  if (q.isError) return "unknown";
  if (q.data === undefined) return undefined; // still loading: no badge yet
  return q.data ? "on" : "off";
}

function Badge({ state }: { state: State }) {
  const { t } = useTranslation();
  return (
    <span
      className={cn(
        "self-start rounded-full px-2.5 py-1 text-xs font-bold",
        state === "on" && "bg-success/15 text-success",
        state === "error" && "bg-danger/15 text-danger",
        (state === "off" || state === "unknown") && "bg-surface-2 text-on-surface-variant",
      )}
    >
      {t(`integrations.state.${state}`)}
    </span>
  );
}

function Card({ id, state, children, action }: { id: string; state?: State; children?: ReactNode; action: ReactNode }) {
  const { t } = useTranslation();
  return (
    <section aria-labelledby={`int-${id}`} className="flex flex-col gap-2 rounded-m3-lg border border-outline-variant bg-surface-1 p-5">
      <h3 id={`int-${id}`} className="text-base font-bold text-on-surface">{t(`integrations.cards.${id}.title`)}</h3>
      <p className="text-sm text-on-surface-variant">{t(`integrations.cards.${id}.desc`)}</p>
      {children}
      {state && <Badge state={state} />}
      <div className="mt-auto pt-1">{action}</div>
    </section>
  );
}

function Configure({ to }: { to: string }) {
  const { t } = useTranslation();
  return (
    <Link to={to} className="text-sm font-semibold text-primary underline-offset-2 hover:underline">
      {t("integrations.configure")}
    </Link>
  );
}

/** Event export: on with an active destination, "error" when every active one is failing. */
function useSiemState(): State | undefined {
  const q = useQuery({ queryKey: ["integrations-state", "siem"], queryFn: () => eventExportApi.list().then((r) => r.data), retry: false });
  if (q.isError) return "unknown";
  if (q.data === undefined) return undefined;
  const active = q.data.filter((d) => d.enabled);
  if (active.length === 0) return "off";
  return active.every((d) => d.status?.last_error) ? "error" : "on";
}

/** Gestión → Integraciones: what NetLoom talks to, in one place, with a link to where each is set up. */
export function IntegrationsPage() {
  const { t } = useTranslation();
  const sso = useFlag("sso", () => systemApi.getSso().then((r) => r.data.oidc_enabled));
  const scim = useFlag("scim", () => scimApi.listTokens().then((r) => r.data.length > 0));
  const ad = useFlag("ad", () => systemApi.getADConfig().then((r) => r.data.ad_enabled));
  const api = useFlag("api", () => tokensApi.list().then((r) => r.data.length > 0));
  const siem = useSiemState();
  const metricsUrl = `${window.location.origin}/metrics`;

  const group = (id: string, children: ReactNode) => (
    <section aria-labelledby={`int-group-${id}`} className="space-y-3">
      <h2 id={`int-group-${id}`} className="text-lg font-bold text-on-surface">{t(`integrations.groups.${id}`)}</h2>
      {children}
    </section>
  );
  const grid = "grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3";

  return (
    <div className="space-y-8 pb-16">
      <header>
        <h1 className="text-[26px] font-extrabold tracking-tight text-on-surface">{t("integrations.title")}</h1>
        <p className="mt-1.5 max-w-2xl text-sm text-on-surface-variant">{t("integrations.intro")}</p>
      </header>

      {group("identity", (
        <div className={grid}>
          <Card id="sso" state={sso} action={<Configure to="/system/sso" />} />
          <Card id="scim" state={scim} action={<Configure to="/system/sso" />} />
          <Card id="ad" state={ad} action={<Configure to="/system/ad" />} />
        </div>
      ))}

      {group("posture", (
        <div className="rounded-m3-lg border border-outline-variant bg-surface-1 p-5">
          <DeviceIntegrations />
        </div>
      ))}

      {group("automation", (
        <div className={grid}>
          <Card id="api" state={api} action={<Configure to="/system/tokens" />} />
          <Card id="siem" state={siem} action={<Configure to="/system/siem" />} />
          <Card
            id="terraform"
            action={
              <a href={TERRAFORM_DOCS} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-sm font-semibold text-primary underline-offset-2 hover:underline">
                {t("integrations.docs")} <ExternalLink className="size-3.5" aria-hidden />
              </a>
            }
          />
          <Card id="prometheus" action={<code className="break-all rounded-m3-sm bg-surface-2 px-2 py-1 font-mono text-xs text-on-surface">{metricsUrl}</code>} />
        </div>
      ))}
    </div>
  );
}
