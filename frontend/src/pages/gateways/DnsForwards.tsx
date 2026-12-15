import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { gatewaysApi } from "@/api/gateways";
import { groupsApi } from "@/api/networks";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";

function apiError(err: unknown): string | null {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && detail[0]?.msg) return String(detail[0].msg).replace(/^Value error, /, "");
  return null;
}

/** Split DNS: a domain resolved by other DNS servers, for some groups or the whole organization. */
export function DnsForwards({ dnsEnabled }: { dnsEnabled: boolean }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const list = useQuery({ queryKey: ["dns-forwards"], queryFn: () => gatewaysApi.forwards().then((r) => r.data) });
  const groups = useQuery({ queryKey: ["groups"], queryFn: () => groupsApi.list().then((r) => r.data) });
  const [domain, setDomain] = useState("");
  const [servers, setServers] = useState("");
  const [picked, setPicked] = useState<number[]>([]);
  const refresh = () => qc.invalidateQueries({ queryKey: ["dns-forwards"] });

  const add = useMutation({
    mutationFn: () =>
      gatewaysApi.addForward({
        domain: domain.trim(),
        servers: servers.split(",").map((s) => s.trim()).filter(Boolean),
        group_ids: picked,
      }),
    onSuccess: () => {
      setDomain("");
      setServers("");
      setPicked([]);
      refresh();
    },
  });
  const toggle = useMutation({
    mutationFn: ({ id, enabled }: { id: number; enabled: boolean }) => gatewaysApi.updateForward(id, { enabled }),
    onSuccess: refresh,
  });
  const remove = useMutation({ mutationFn: (id: number) => gatewaysApi.deleteForward(id), onSuccess: refresh });
  const groupName = (id: number) => groups.data?.find((g) => g.id === id)?.name ?? `#${id}`;

  return (
    <div className="mt-8">
      <h3 className="mb-1 font-bold text-on-surface">{t("gateways.forwards.title")}</h3>
      <p className="mb-3 text-xs text-on-surface-variant">{t("gateways.forwards.desc")}</p>
      {!dnsEnabled && (
        <p role="status" className="mb-3 rounded-m3-md bg-warning/10 px-3 py-2 text-xs text-on-surface">
          {t("gateways.forwards.dnsOff")}
        </p>
      )}
      {(list.data ?? []).length > 0 && (
        <table aria-label={t("gateways.forwards.title")} className="w-full text-left text-sm">
          <thead className="text-xs text-on-surface-variant">
            <tr>
              <th scope="col" className="py-2">{t("gateways.forwards.domain")}</th>
              <th scope="col" className="py-2">{t("gateways.forwards.servers")}</th>
              <th scope="col" className="py-2">{t("gateways.forwards.who")}</th>
              <th scope="col" className="py-2"><span className="sr-only">{t("gateways.dns.actions")}</span></th>
            </tr>
          </thead>
          <tbody>
            {(list.data ?? []).map((f) => (
              <tr key={f.id} className="border-t border-outline-variant/40">
                <td className="py-2 font-mono">{f.domain}</td>
                <td className="py-2 font-mono text-xs">{f.servers.join(", ")}</td>
                <td className="py-2 text-xs">
                  {f.group_ids.length ? f.group_ids.map(groupName).join(", ") : t("gateways.forwards.everyone")}
                </td>
                <td className="py-2">
                  <div className="flex items-center justify-end gap-2">
                    <Switch
                      checked={f.enabled}
                      onCheckedChange={(v) => toggle.mutate({ id: f.id, enabled: v })}
                      aria-label={t("gateways.forwards.enabledAria", { domain: f.domain })}
                    />
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      aria-label={t("gateways.forwards.delete", { domain: f.domain })}
                      onClick={() => remove.mutate(f.id)}
                    >
                      <Trash2 className="size-4" aria-hidden />
                    </Button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <form
        className="mt-4 space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          add.mutate();
        }}
      >
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="space-y-1 text-sm text-on-surface">
            <span className="block">{t("gateways.forwards.domain")}</span>
            <Input value={domain} placeholder="corp.local" onChange={(e) => setDomain(e.target.value)} />
          </label>
          <label className="space-y-1 text-sm text-on-surface">
            <span className="block">{t("gateways.forwards.servers")}</span>
            <Input value={servers} placeholder="10.10.10.53, 10.10.10.54" onChange={(e) => setServers(e.target.value)} />
          </label>
        </div>
        {(groups.data ?? []).length > 0 && (
          <fieldset>
            <legend className="text-xs text-on-surface-variant">{t("gateways.forwards.groups")}</legend>
            <div className="mt-1 flex flex-wrap gap-3">
              {(groups.data ?? []).map((g) => (
                <label key={g.id} className="flex min-h-11 cursor-pointer items-center gap-2 text-sm text-on-surface">
                  <input
                    type="checkbox"
                    checked={picked.includes(g.id)}
                    onChange={(e) => setPicked(e.target.checked ? [...picked, g.id] : picked.filter((x) => x !== g.id))}
                  />
                  {g.name}
                </label>
              ))}
            </div>
          </fieldset>
        )}
        <Button type="submit" disabled={add.isPending || !domain.trim() || !servers.trim()}>
          <Plus className="size-4" aria-hidden /> {t("gateways.forwards.add")}
        </Button>
        {add.isError && (
          <p role="alert" className="text-xs text-danger">{apiError(add.error) ?? t("gateways.forwards.addError")}</p>
        )}
      </form>
    </div>
  );
}
