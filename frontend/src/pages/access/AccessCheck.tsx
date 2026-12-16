import { useMutation, useQuery } from "@tanstack/react-query";
import { CheckCircle2, XCircle } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { accessApi } from "@/api/access";
import { parseServerDate } from "@/api/alerts";
import { peersApi } from "@/api/peers";
import { cn } from "@/lib/utils";
import { isValidDomain } from "@/lib/domain";

const IPV4 = /^(25[0-5]|2[0-4]\d|1?\d?\d)(\.(25[0-5]|2[0-4]\d|1?\d?\d)){3}$/;

export function isValidIp(ip: string): boolean {
  const v = ip.trim();
  return IPV4.test(v) || (v.includes(":") && /^[0-9a-fA-F:]+$/.test(v));
}

export function AccessCheck() {
  const { t } = useTranslation();
  const [peerId, setPeerId] = useState("");
  const [ip, setIp] = useState("");
  const [ipError, setIpError] = useState(false);
  const { data: peers = [] } = useQuery({ queryKey: ["peers"], queryFn: () => peersApi.list().then((r) => r.data) });
  const devices = peers.filter((p) => !p.is_system && p.peer_type !== "server");
  const check = useMutation({ mutationFn: () => accessApi.check(Number(peerId), ip.trim()).then((r) => r.data) });

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!isValidIp(ip) && !isValidDomain(ip)) {
      setIpError(true);
      return;
    }
    setIpError(false);
    check.mutate();
  };

  const field = "min-h-11 w-full rounded-m3-md border border-outline-variant bg-surface-dim px-3 text-sm text-on-surface focus:border-primary focus:outline-none";
  const r = check.data;

  return (
    <form onSubmit={submit} className="flex flex-col gap-2.5 rounded-m3-xl border border-outline-variant bg-surface-1 p-5">
      <h2 className="text-lg font-extrabold text-on-surface">{t("access.check.title")}</h2>
      <label htmlFor="check-from" className="text-xs font-bold text-muted-fg">{t("access.check.from")}</label>
      <select id="check-from" value={peerId} onChange={(e) => setPeerId(e.target.value)} required className={field}>
        <option value="">{t("access.check.choose")}</option>
        {devices.map((d) => (
          <option key={d.id} value={d.id}>{d.name}</option>
        ))}
      </select>
      <label htmlFor="check-to" className="text-xs font-bold text-muted-fg">{t("access.check.to")}</label>
      <input
        id="check-to"
        value={ip}
        onChange={(e) => setIp(e.target.value)}
        placeholder="10.10.10.25 · intranet.empresa.com"
        aria-invalid={ipError}
        aria-describedby={ipError ? "check-to-danger" : undefined}
        className={cn(field, "font-mono")}
      />
      {ipError && <p id="check-to-danger" className="text-xs font-semibold text-danger">{t("access.check.invalidIp")}</p>}
      <button
        type="submit"
        disabled={!peerId || check.isPending}
        className="mt-1 min-h-11 rounded-full bg-primary px-5 text-sm font-extrabold text-on-primary disabled:opacity-50"
      >
        {t("access.check.submit")}
      </button>
      {r && (
        <div
          role="status"
          className={cn(
            "mt-1 flex gap-2.5 rounded-m3-md px-3.5 py-3 text-[13px] leading-relaxed",
            r.allowed ? "bg-success/12 text-on-surface" : "bg-danger/12 text-on-surface",
          )}
        >
          {r.allowed ? <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success" aria-hidden /> : <XCircle className="mt-0.5 size-4 shrink-0 text-danger" aria-hidden />}
          <span>
            <strong>{r.allowed ? t("access.check.allowed") : t("access.check.blocked")}</strong>
            {r.via.length > 0 && <> · {t("access.check.by", { via: r.via.map((v) => t(`access.via.${v.kind}`, { name: v.name })).join(", ") })}</>}
            <span className="block">{t(`access.check.reason.${r.reason}`)}</span>
            {(r.ports?.length ?? 0) > 0 && (
              <span className="block">{t("access.check.ports", { ports: (r.ports ?? []).join(", ") })}</span>
            )}
            {r.domain && (r.resolved_ips?.length ?? 0) > 0 && (
              <span className="block">
                {t("access.check.domainIps", { domain: r.domain, ips: (r.resolved_ips ?? []).join(", ") })}
                {r.resolved_at && (
                  <span className="block text-xs text-on-surface-variant">
                    {t("access.check.domainResolvedAt", { when: parseServerDate(r.resolved_at).toLocaleString() })}
                  </span>
                )}
              </span>
            )}
            {r.blocked_ip && <span className="block font-semibold">{t("access.check.blockedIp", { ip: r.blocked_ip })}</span>}
            {r.network_name && <span className="block text-xs text-on-surface-variant">{t("access.check.network", { name: r.network_name })}</span>}
          </span>
        </div>
      )}
    </form>
  );
}
