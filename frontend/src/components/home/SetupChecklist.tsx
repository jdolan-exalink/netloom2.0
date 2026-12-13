import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, ChevronRight, Circle, X } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { alertsApi } from "@/api/alerts";
import { cn } from "@/lib/utils";

export const CHECKLIST_DISMISS_KEY = "netloom.setupChecklistDismissed";

function readDismissed(): boolean {
  try {
    return localStorage.getItem(CHECKLIST_DISMISS_KEY) === "1";
  } catch {
    return false;
  }
}

/** Home "Primeros pasos": what is still missing, from real server state (GET /api/setup/checklist). */
export function SetupChecklist() {
  const { t } = useTranslation();
  const [dismissed, setDismissed] = useState(readDismissed);
  const { data } = useQuery({
    queryKey: ["setup-checklist"],
    queryFn: () => alertsApi.checklist().then((r) => r.data),
    enabled: !dismissed,
    staleTime: 60_000,
  });

  if (dismissed || !data) return null;

  const dismiss = () => {
    try {
      localStorage.setItem(CHECKLIST_DISMISS_KEY, "1");
    } catch {
      /* storage blocked */
    }
    setDismissed(true);
  };
  const complete = data.done >= data.total;

  return (
    <section aria-labelledby="setup-checklist-title" className="rounded-m3-xl border border-outline-variant bg-surface-1 p-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h2 id="setup-checklist-title" className="text-base font-extrabold text-on-surface">{t("alerts.checklist.title")}</h2>
          <p className="mt-0.5 text-xs text-on-surface-variant">
            {complete ? t("alerts.checklist.allDone") : t("alerts.checklist.progress", { done: data.done, total: data.total })}
          </p>
        </div>
        <button
          type="button"
          onClick={dismiss}
          className="flex min-h-11 items-center gap-1.5 rounded-full px-3 text-xs font-bold text-on-surface-variant hover:bg-surface-2"
        >
          <X className="size-4" aria-hidden />
          {t("alerts.checklist.dismiss")}
        </button>
      </div>
      <div
        className="mt-3 h-1.5 overflow-hidden rounded-full bg-surface-2"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={data.total}
        aria-valuenow={data.done}
        aria-label={t("alerts.checklist.progress", { done: data.done, total: data.total })}
      >
        <div className="h-full rounded-full bg-primary" style={{ width: `${data.total ? (100 * data.done) / data.total : 0}%` }} />
      </div>
      <ul className="mt-3 grid gap-1 sm:grid-cols-2">
        {data.items.map((item) => {
          const label = t(`alerts.checklist.items.${item.id}`, { defaultValue: item.id });
          return (
            <li key={item.id} data-done={String(item.done)}>
              <Link
                to={item.link}
                aria-label={`${label} — ${item.done ? t("alerts.checklist.done") : t("alerts.checklist.go")}`}
                className={cn(
                  "flex min-h-11 items-center gap-3 rounded-m3-md px-3 text-sm hover:bg-surface-2",
                  item.done ? "text-on-surface-variant" : "text-on-surface",
                )}
              >
                {item.done ? (
                  <CheckCircle2 className="size-4 shrink-0 text-success" aria-hidden />
                ) : (
                  <Circle className="size-4 shrink-0 text-muted-fg" aria-hidden />
                )}
                <span className={cn("flex-1", item.done && "line-through decoration-outline")}>{label}</span>
                {item.optional && (
                  <span className="rounded-full bg-surface-2 px-2 py-0.5 text-[10px] font-bold uppercase text-muted-fg">
                    {t("alerts.checklist.optional")}
                  </span>
                )}
                {!item.done && <ChevronRight className="size-4 shrink-0 text-muted-fg" aria-hidden />}
              </Link>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
