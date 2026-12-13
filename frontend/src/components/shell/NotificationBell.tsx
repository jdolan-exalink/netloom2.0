import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Bell, Check, Info, XCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { alertsApi, parseServerDate, type Alert, type AlertSeverity } from "@/api/alerts";
import { cn } from "@/lib/utils";

const SEVERITY: Record<AlertSeverity, { icon: typeof Info; tone: string }> = {
  info: { icon: Info, tone: "text-primary" },
  warning: { icon: AlertTriangle, tone: "text-warning" },
  critical: { icon: XCircle, tone: "text-danger" },
};

export function relativeTime(iso: string, lang: string, now = Date.now()): string | null {
  const secs = Math.round((parseServerDate(iso).getTime() - now) / 1000);
  if (Number.isNaN(secs)) return null;
  if (Math.abs(secs) < 60) return null;
  const rtf = new Intl.RelativeTimeFormat(lang, { numeric: "auto" });
  const mins = Math.round(secs / 60);
  if (Math.abs(mins) < 60) return rtf.format(mins, "minute");
  const hours = Math.round(mins / 60);
  if (Math.abs(hours) < 48) return rtf.format(hours, "hour");
  return rtf.format(Math.round(hours / 24), "day");
}

function AlertRow({ alert, onAck, busy }: { alert: Alert; onAck: () => void; busy: boolean }) {
  const { t, i18n } = useTranslation();
  const sev = SEVERITY[alert.severity] ?? SEVERITY.info;
  const Icon = sev.icon;
  const when = relativeTime(alert.created_at, i18n.language) ?? t("alerts.time.justNow");
  const title = t(`alerts.kinds.${alert.kind}`, { defaultValue: alert.kind });
  return (
    <li className={cn("flex gap-3 rounded-m3-md px-3 py-2.5", alert.acknowledged_at ? "opacity-70" : "bg-surface-2")}>
      <Icon className={cn("mt-0.5 size-4 shrink-0", sev.tone)} aria-hidden />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-bold text-on-surface">
          {title}
          {alert.subject && <span className="font-semibold text-on-surface-variant"> · {alert.subject}</span>}
        </p>
        <p className="mt-0.5 text-xs text-on-surface-variant">{alert.message}</p>
        <p className="mt-1 text-[11px] text-muted-fg">
          <span className={sev.tone}>{t(`alerts.severity.${alert.severity}`)}</span> ·{" "}
          <time dateTime={alert.created_at} title={parseServerDate(alert.created_at).toLocaleString()}>{when}</time>
        </p>
      </div>
      {alert.acknowledged_at ? (
        <span className="flex shrink-0 items-center gap-1 self-start text-xs text-muted-fg">
          <Check className="size-3.5" aria-hidden />
          {t("alerts.bell.acked")}
        </span>
      ) : (
        <button
          type="button"
          onClick={onAck}
          disabled={busy}
          className="min-h-11 shrink-0 self-start rounded-full px-3 text-xs font-bold text-primary hover:bg-primary/10 disabled:opacity-50"
        >
          {t("alerts.bell.ack")}
        </button>
      )}
    </li>
  );
}

/** Header bell: open alerts with a badge (unacknowledged count) and a panel to acknowledge them. */
export function NotificationBell() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);

  const { data: alerts = [], isError } = useQuery({
    queryKey: ["alerts", "open"],
    queryFn: () => alertsApi.list("open").then((r) => r.data),
    // react-query pauses interval refetches while the tab is hidden.
    refetchInterval: 45_000,
    staleTime: 15_000,
  });

  const ack = useMutation({
    mutationFn: (id: number) => alertsApi.ack(id).then((r) => r.data),
    onSuccess: (updated) => {
      qc.setQueryData<Alert[]>(["alerts", "open"], (prev) => prev?.map((a) => (a.id === updated.id ? updated : a)));
      void qc.invalidateQueries({ queryKey: ["alerts"] });
    },
  });

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setOpen(false);
      buttonRef.current?.focus();
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const pending = alerts.filter((a) => !a.acknowledged_at).length;
  const critical = alerts.some((a) => !a.acknowledged_at && a.severity === "critical");

  return (
    <div ref={rootRef} className="relative">
      <button
        ref={buttonRef}
        type="button"
        aria-label={pending ? t("alerts.bell.labelCount", { count: pending }) : t("alerts.bell.label")}
        aria-expanded={open}
        aria-haspopup="dialog"
        aria-controls="alerts-panel"
        onClick={() => setOpen((v) => !v)}
        className="relative flex size-11 items-center justify-center rounded-full border border-outline-variant text-on-surface-variant hover:bg-surface-2"
      >
        <Bell className="size-4" aria-hidden />
        {pending > 0 && (
          <span
            data-testid="alerts-badge"
            aria-hidden
            className={cn(
              "absolute -right-1 -top-1 flex h-5 min-w-5 items-center justify-center rounded-full px-1 text-[11px] font-extrabold",
              critical ? "bg-danger text-on-danger" : "bg-warning text-on-warning",
            )}
          >
            {pending > 99 ? "99+" : pending}
          </span>
        )}
      </button>

      {open && (
        <div
          id="alerts-panel"
          role="dialog"
          aria-label={t("alerts.bell.title")}
          className="absolute right-0 z-50 mt-2 w-[min(24rem,calc(100vw-2rem))] rounded-m3-lg border border-outline-variant bg-surface-1 p-2 shadow-2xl"
        >
          <p className="px-2 pb-2 pt-1 text-[10px] font-bold uppercase tracking-[0.14em] text-muted-fg">{t("alerts.bell.title")}</p>
          {isError ? (
            <p className="px-3 py-4 text-sm text-danger">{t("alerts.bell.error")}</p>
          ) : alerts.length === 0 ? (
            <p className="px-3 py-4 text-sm text-on-surface-variant">{t("alerts.bell.empty")}</p>
          ) : (
            <ul className="flex max-h-[60vh] flex-col gap-1.5 overflow-y-auto">
              {alerts.map((a) => (
                <AlertRow key={a.id} alert={a} busy={ack.isPending} onAck={() => ack.mutate(a.id)} />
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
