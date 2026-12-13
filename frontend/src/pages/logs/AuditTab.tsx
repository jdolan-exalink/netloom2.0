import { useQuery } from "@tanstack/react-query";
import { ArrowRight, ChevronDown, ChevronRight } from "lucide-react";
import { Fragment, useState } from "react";
import { useTranslation } from "react-i18next";
import { parseServerDate } from "@/api/alerts";
import { auditApi, type AuditLog } from "@/api/audit";
import { usersApi } from "@/api/users";

export type FieldChange = { old: unknown; new: unknown };

export function parseChanges(raw: string | null | undefined): Record<string, FieldChange> | null {
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" && Object.keys(parsed).length ? parsed : null;
  } catch {
    return null;
  }
}

function Value({ v, kind }: { v: unknown; kind: "old" | "new" }) {
  const { t } = useTranslation();
  const empty = v === null || v === undefined || v === "";
  const text = empty ? t("alerts.audit.empty_value") : typeof v === "object" ? JSON.stringify(v) : String(v);
  return (
    <span
      data-diff={kind}
      className={
        kind === "old"
          ? "rounded bg-danger/10 px-1.5 py-0.5 font-mono text-xs text-danger line-through decoration-danger/40"
          : "rounded bg-success/10 px-1.5 py-0.5 font-mono text-xs text-success"
      }
    >
      {text}
    </span>
  );
}

/** "field: old → new" for every changed field of an audit entry. */
export function AuditDiff({ changes, label }: { changes: Record<string, FieldChange>; label?: string }) {
  return (
    <dl aria-label={label} className="grid grid-cols-[max-content_1fr] items-center gap-x-4 gap-y-1.5">
      {Object.entries(changes).map(([field, c]) => (
        <Fragment key={field}>
          <dt className="font-mono text-xs text-on-surface-variant">{field}</dt>
          <dd className="flex flex-wrap items-center gap-2">
            <Value v={c.old} kind="old" />
            <ArrowRight className="size-3.5 text-muted-fg" aria-hidden />
            <Value v={c.new} kind="new" />
          </dd>
        </Fragment>
      ))}
    </dl>
  );
}

function AuditRow({ entry, actor }: { entry: AuditLog; actor: string }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const changes = parseChanges(entry.changes);
  const details = entry.details && entry.details !== "null" ? entry.details : null;
  const expandable = Boolean(changes || details);
  const target = entry.target_type ? `${entry.target_type}${entry.target_id != null ? ` #${entry.target_id}` : ""}` : "—";

  return (
    <>
      <tr className="border-b border-outline-variant last:border-0 hover:bg-surface-2/20">
        <td className="px-4 py-2">
          {expandable ? (
            <button
              type="button"
              aria-expanded={open}
              aria-label={`${entry.action} ${target}`}
              onClick={() => setOpen((v) => !v)}
              className="flex size-11 items-center justify-center rounded-full text-on-surface-variant hover:bg-surface-2"
            >
              {open ? <ChevronDown className="size-4" aria-hidden /> : <ChevronRight className="size-4" aria-hidden />}
            </button>
          ) : (
            <span className="block size-11" />
          )}
        </td>
        <td className="whitespace-nowrap px-4 py-2 font-mono text-xs text-on-surface-variant">
          {parseServerDate(entry.timestamp).toLocaleString()}
        </td>
        <td className="px-4 py-2 font-mono text-xs text-on-surface">{entry.action}</td>
        <td className="px-4 py-2 text-xs text-on-surface-variant">{target}</td>
        <td className="px-4 py-2 text-xs text-on-surface-variant">{actor}</td>
        <td className="px-4 py-2 text-xs text-on-surface-variant">
          {changes ? t("alerts.audit.fieldsChanged", { count: Object.keys(changes).length }) : "—"}
        </td>
      </tr>
      {open && expandable && (
        <tr className="bg-surface-2/10">
          <td colSpan={6} className="px-4 py-3">
            <div className="ml-12 space-y-3">
              {changes && <AuditDiff changes={changes} label={t("alerts.audit.diffLabel", { action: entry.action })} />}
              {details && (
                <div>
                  <p className="text-xs font-medium text-on-surface-variant">{t("alerts.audit.details")}</p>
                  <pre className="mt-1 overflow-x-auto rounded bg-surface-2 p-3 text-xs">{details}</pre>
                </div>
              )}
            </div>
          </td>
        </tr>
      )}
    </>
  );
}

export function AuditTab() {
  const { t } = useTranslation();
  const { data: entries = [], isLoading } = useQuery({
    queryKey: ["audit"],
    queryFn: () => auditApi.list({ limit: 200 }).then((r) => r.data),
    refetchInterval: 30_000,
  });
  const { data: users = [] } = useQuery({
    queryKey: ["users", "audit-names"],
    queryFn: () => usersApi.list().then((r) => r.data),
    staleTime: 5 * 60_000,
  });
  const names = new Map(users.map((u) => [u.id, u.username]));

  return (
    <section className="rounded-m3-xl border border-outline-variant bg-surface-1">
      <header className="px-4 pb-2 pt-4">
        <h2 className="text-sm font-bold text-on-surface">{t("alerts.audit.title")}</h2>
        <p className="mt-0.5 text-xs text-on-surface-variant">{t("alerts.audit.description")}</p>
      </header>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-outline-variant bg-surface-2/40">
              <th className="w-8 px-4 py-2" />
              <th className="px-4 py-2 text-left font-medium">{t("alerts.audit.col.date")}</th>
              <th className="px-4 py-2 text-left font-medium">{t("alerts.audit.col.action")}</th>
              <th className="px-4 py-2 text-left font-medium">{t("alerts.audit.col.target")}</th>
              <th className="px-4 py-2 text-left font-medium">{t("alerts.audit.col.actor")}</th>
              <th className="px-4 py-2 text-left font-medium">{t("alerts.audit.col.changes")}</th>
            </tr>
          </thead>
          <tbody>
            {isLoading ? (
              <tr><td colSpan={6} className="px-4 py-8 text-center text-on-surface-variant">{t("common.loading")}</td></tr>
            ) : entries.length === 0 ? (
              <tr><td colSpan={6} className="px-4 py-8 text-center text-on-surface-variant">{t("alerts.audit.empty")}</td></tr>
            ) : (
              entries.map((e) => (
                <AuditRow
                  key={e.id}
                  entry={e}
                  actor={e.user_id == null ? t("alerts.audit.system") : names.get(e.user_id) ?? `#${e.user_id}`}
                />
              ))
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
