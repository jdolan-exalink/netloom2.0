import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, Globe, Plus, Server, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { gatewaysApi, type DnsRecord } from "@/api/gateways";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";
import { EmptyState, ErrorState, LoadingRows } from "@/components/ui/page-state";
import { Switch } from "@/components/ui/switch";
import { cn } from "@/lib/utils";
import { DnsForwards } from "./DnsForwards";

function errorText(err: unknown): string {
  const d = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.map((x) => (x as { msg?: string }).msg ?? "").join(" ");
  return String(err);
}

const card = "rounded-m3-xl border border-outline-variant bg-surface-1 p-6";

function Dot({ on }: { on: boolean }) {
  const { t } = useTranslation();
  return (
    <span className="inline-flex items-center gap-1.5 text-xs text-on-surface-variant">
      <span className={cn("size-2 rounded-full", on ? "bg-success" : "bg-outline")} aria-hidden />
      {on ? t("gateways.online") : t("gateways.offline")}
    </span>
  );
}

export function GatewaysPage() {
  const { t } = useTranslation();
  return (
    <div className="space-y-6 pb-16">
      <header>
        <h1 className="text-[26px] font-extrabold tracking-tight text-on-surface">{t("gateways.title")}</h1>
        <p className="mt-1.5 max-w-2xl text-sm text-on-surface-variant">{t("gateways.intro")}</p>
      </header>
      <ExitCard />
      <SitesCard />
      <p className="rounded-m3-lg border border-outline-variant px-4 py-3 text-sm text-on-surface-variant">
        {t("gateways.dnsMoved")}{" "}
        <Link to="/dns" className="font-semibold text-primary underline-offset-2 hover:underline">{t("gateways.dnsMovedLink")}</Link>
      </p>
    </div>
  );
}

function SitesCard() {
  const { t } = useTranslation();
  const q = useQuery({ queryKey: ["gateways"], queryFn: () => gatewaysApi.get().then((r) => r.data) });
  return (
    <section className={card} aria-labelledby="gw-sites">
      <h2 id="gw-sites" className="flex items-center gap-2 text-lg font-bold text-on-surface">
        <Building2 className="size-5 text-primary" aria-hidden /> {t("gateways.sites.title")}
      </h2>
      <p className="mt-1 mb-4 text-sm text-on-surface-variant">{t("gateways.sites.desc")}</p>
      {q.isLoading ? (
        <LoadingRows rows={2} />
      ) : q.isError ? (
        <ErrorState message={errorText(q.error)} onRetry={() => void q.refetch()} />
      ) : !q.data?.sites.length ? (
        <EmptyState message={t("gateways.sites.empty")} action={<Link className="text-primary underline" to="/networks">{t("gateways.sites.goNetworks")}</Link>} />
      ) : (
        <ul className="divide-y divide-surface-2">
          {q.data.sites.map((s) => (
            <li key={s.peer_id} className="flex flex-wrap items-center gap-x-6 gap-y-1 py-3">
              <Link to={`/peers/${s.peer_id}`} className="min-w-40 font-semibold text-on-surface hover:underline">{s.name}</Link>
              <span className="font-mono text-xs text-on-surface-variant">{s.address.split("/")[0]}</span>
              <span className="flex flex-1 flex-wrap gap-1.5">
                {s.subnets.length ? s.subnets.map((n) => (
                  <span key={n} className="rounded-full bg-surface-2 px-2.5 py-0.5 font-mono text-xs text-on-surface">{n}</span>
                )) : <span className="text-xs text-muted-fg">{t("gateways.sites.noLan")}</span>}
              </span>
              <Dot on={s.online} />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function ExitCard() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["gateways"], queryFn: () => gatewaysApi.get().then((r) => r.data) });
  const [pending, setPending] = useState<number | null | undefined>(undefined);
  const save = useMutation({
    mutationFn: (id: number | null) => gatewaysApi.setExit(id).then((r) => r.data),
    onSuccess: (data) => qc.setQueryData(["gateways"], data),
    onSettled: () => setPending(undefined),
  });
  const current = q.data?.exit_candidates.find((c) => c.peer_id === q.data?.exit_peer_id);
  const target = q.data?.exit_candidates.find((c) => c.peer_id === pending);

  return (
    <section className={card} aria-labelledby="gw-exit">
      <h2 id="gw-exit" className="flex items-center gap-2 text-lg font-bold text-on-surface">
        <Globe className="size-5 text-primary" aria-hidden /> {t("gateways.exit.title")}
      </h2>
      <p className="mt-1 mb-4 max-w-3xl text-sm text-on-surface-variant">{t("gateways.exit.desc")}</p>
      {q.data && (
        <div className="flex flex-wrap items-end gap-3">
          <label className="flex flex-col gap-1 text-sm font-semibold text-on-surface">
            {t("gateways.exit.label")}
            <select
              className="min-h-11 min-w-64 rounded-m3-md border border-outline bg-surface px-3 text-on-surface"
              value={q.data.exit_peer_id ?? ""}
              onChange={(e) => setPending(e.target.value ? Number(e.target.value) : null)}
            >
              <option value="">{t("gateways.exit.hub")}</option>
              {q.data.exit_candidates.map((c) => (
                <option key={c.peer_id} value={c.peer_id}>
                  {c.name}{c.online ? "" : ` (${t("gateways.offline")})`}
                </option>
              ))}
            </select>
          </label>
          {current && <Dot on={current.online} />}
        </div>
      )}
      {current && !current.online && (
        <p role="alert" className="mt-3 text-sm font-semibold text-danger">{t("gateways.exit.offlineWarn", { name: current.name })}</p>
      )}
      {save.isError && <p role="alert" className="mt-3 text-sm text-danger">{errorText(save.error)}</p>}
      {pending !== undefined && (
        <ConfirmDialog
          open
          busy={save.isPending}
          title={pending === null ? t("gateways.exit.confirmHubTitle") : t("gateways.exit.confirmTitle", { name: target?.name })}
          body={pending === null ? t("gateways.exit.confirmHubBody") : t("gateways.exit.confirmBody")}
          action={t("gateways.exit.apply")}
          onCancel={() => setPending(undefined)}
          onConfirm={() => save.mutate(pending)}
        />
      )}
    </section>
  );
}

export function DnsCard() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const settings = useQuery({ queryKey: ["dns"], queryFn: () => gatewaysApi.dns().then((r) => r.data) });
  const records = useQuery({ queryKey: ["dns-records"], queryFn: () => gatewaysApi.records().then((r) => r.data) });
  const [domain, setDomain] = useState("");
  const [upstream, setUpstream] = useState("");
  useEffect(() => {
    if (settings.data) {
      setDomain(settings.data.domain);
      setUpstream(settings.data.upstream ?? "");
    }
  }, [settings.data]);
  const save = useMutation({
    mutationFn: (body: Parameters<typeof gatewaysApi.updateDns>[0]) => gatewaysApi.updateDns(body).then((r) => r.data),
    onSuccess: (data) => {
      qc.setQueryData(["dns"], data);
      qc.invalidateQueries({ queryKey: ["dns-records"] });
    },
  });
  const [name, setName] = useState("");
  const [address, setAddress] = useState("");
  const add = useMutation({
    mutationFn: () => gatewaysApi.addRecord(name, address),
    onSuccess: () => {
      setName("");
      setAddress("");
      qc.invalidateQueries({ queryKey: ["dns-records"] });
    },
  });
  const [removing, setRemoving] = useState<DnsRecord | null>(null);
  const remove = useMutation({
    mutationFn: (id: number) => gatewaysApi.deleteRecord(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["dns-records"] }),
    onSettled: () => setRemoving(null),
  });
  const s = settings.data;

  return (
    <section className={card} aria-labelledby="gw-dns">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h2 id="gw-dns" className="flex items-center gap-2 text-lg font-bold text-on-surface">
            <Server className="size-5 text-primary" aria-hidden /> {t("gateways.dns.title")}
          </h2>
          <p className="mt-1 max-w-3xl text-sm text-on-surface-variant">
            {s ? t("gateways.dns.desc", { ip: s.hub_ip, domain: s.domain }) : null}
          </p>
        </div>
        {s && (
          <Switch
            checked={s.enabled}
            disabled={save.isPending}
            onCheckedChange={(v) => save.mutate({ enabled: v })}
            aria-label={t("gateways.dns.enable")}
          />
        )}
      </div>
      {s && !s.enabled && <p className="mt-2 text-xs text-on-surface-variant">{t("gateways.dns.restartNote")}</p>}

      {s && (
        <form
          className="mt-5 grid gap-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end"
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate({ domain, upstream });
          }}
        >
          <label className="flex flex-col gap-1 text-sm font-semibold text-on-surface">
            {t("gateways.dns.domain")}
            <Input value={domain} onChange={(e) => setDomain(e.target.value)} />
          </label>
          <label className="flex flex-col gap-1 text-sm font-semibold text-on-surface">
            {t("gateways.dns.upstream")}
            <Input value={upstream} placeholder={t("gateways.dns.upstreamHint")} onChange={(e) => setUpstream(e.target.value)} />
          </label>
          <Button type="submit" disabled={save.isPending}>{t("gateways.dns.save")}</Button>
        </form>
      )}
      {save.isError && <p role="alert" className="mt-3 text-sm text-danger">{errorText(save.error)}</p>}

      <h3 className="mt-8 mb-2 font-bold text-on-surface">{t("gateways.dns.records")}</h3>
      {records.isLoading ? (
        <LoadingRows rows={3} />
      ) : records.isError ? (
        <ErrorState message={errorText(records.error)} onRetry={() => void records.refetch()} />
      ) : (
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-[11px] font-bold tracking-[0.1em] text-muted-fg uppercase">
              <th scope="col" className="py-2">{t("gateways.dns.name")}</th>
              <th scope="col" className="py-2">{t("gateways.dns.address")}</th>
              <th scope="col" className="py-2">{t("gateways.dns.source")}</th>
              <th scope="col" className="py-2"><span className="sr-only">{t("gateways.dns.actions")}</span></th>
            </tr>
          </thead>
          <tbody>
            {(records.data ?? []).map((r) => (
              <tr key={`${r.fqdn}-${r.address}`} className="border-t border-surface-2">
                <td className="py-2 font-mono text-on-surface">{r.fqdn}</td>
                <td className="py-2 font-mono text-on-surface-variant">{r.address}</td>
                <td className="py-2 text-on-surface-variant">{t(`gateways.dns.src.${r.source}`)}</td>
                <td className="py-2 text-right">
                  {r.id !== null && (
                    <button
                      type="button"
                      onClick={() => setRemoving(r)}
                      aria-label={t("gateways.dns.delete", { name: r.fqdn })}
                      className="inline-flex size-11 items-center justify-center rounded-full text-danger hover:bg-danger/10"
                    >
                      <Trash2 className="size-4" aria-hidden />
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <form
        className="mt-4 grid gap-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end"
        onSubmit={(e) => {
          e.preventDefault();
          add.mutate();
        }}
      >
        <label className="flex flex-col gap-1 text-sm font-semibold text-on-surface">
          {t("gateways.dns.newName")}
          <span className="flex items-center gap-1">
            <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="nas" required />
            <span className="shrink-0 font-mono text-xs text-on-surface-variant">.{s?.domain}</span>
          </span>
        </label>
        <label className="flex flex-col gap-1 text-sm font-semibold text-on-surface">
          {t("gateways.dns.address")}
          <Input value={address} onChange={(e) => setAddress(e.target.value)} placeholder="10.0.0.5" required />
        </label>
        <Button type="submit" variant="outline" disabled={add.isPending}>
          <Plus className="size-4" aria-hidden /> {t("gateways.dns.add")}
        </Button>
      </form>
      {add.isError && <p role="alert" className="mt-3 text-sm text-danger">{errorText(add.error)}</p>}
      {removing && removing.id !== null && (
        <ConfirmDialog
          open
          danger
          busy={remove.isPending}
          title={t("gateways.dns.deleteTitle", { name: removing.fqdn })}
          body={t("gateways.dns.deleteBody")}
          action={t("gateways.dns.deleteAction")}
          onCancel={() => setRemoving(null)}
          onConfirm={() => remove.mutate(removing.id as number)}
        />
      )}
      <DnsForwards dnsEnabled={!!s?.enabled} />
    </section>
  );
}
