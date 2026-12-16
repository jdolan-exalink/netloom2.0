import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { enrollmentApi, type EnrollmentKey } from "@/api/enrollment";
import { groupsApi } from "@/api/networks";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { cn } from "@/lib/utils";

function statusTone(s: EnrollmentKey["status"]) {
  if (s === "active") return "bg-success/15 text-success";
  if (s === "revoked") return "bg-danger/15 text-danger";
  return "bg-surface-2 text-on-surface-variant";
}

/** Enrollment keys with their state; active ones can be revoked (after a confirmation). */
export function EnrollKeyList({ keys, variant }: { keys: EnrollmentKey[]; variant: "compact" | "table" }) {
  const { t, i18n } = useTranslation();
  const qc = useQueryClient();
  const [toRevoke, setToRevoke] = useState<EnrollmentKey | null>(null);
  const groups = useQuery({ queryKey: ["groups"], queryFn: () => groupsApi.list().then((r) => r.data), enabled: variant === "table" });
  const revoke = useMutation({
    mutationFn: (id: number) => enrollmentApi.revoke(id),
    onSuccess: () => {
      setToRevoke(null);
      qc.invalidateQueries({ queryKey: ["enrollment-keys"] });
    },
  });

  const status = (k: EnrollmentKey) => (
    <span className={cn("whitespace-nowrap rounded-full px-2.5 py-1 text-xs font-bold", statusTone(k.status))}>{t(`devices.enroll.status.${k.status}`)}</span>
  );
  const revokeButton = (k: EnrollmentKey) =>
    k.status === "active" && (
      <button type="button" onClick={() => setToRevoke(k)} className="min-h-9 rounded-full px-3 text-xs font-semibold text-danger hover:bg-danger/10">
        {t("devices.enroll.revoke")}
      </button>
    );
  const uses = (k: EnrollmentKey) => t("devices.enroll.usesCount", { uses: k.uses, max: k.max_uses ?? "∞" });
  const groupName = (id: number) => groups.data?.find((g) => g.id === id)?.name ?? `#${id}`;
  const date = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString(i18n.language, { day: "numeric", month: "short", year: "numeric" }) : t("enrollmentKeys.never"));

  if (keys.length === 0) return <p className="text-sm text-on-surface-variant">{t("devices.enroll.none")}</p>;

  return (
    <>
      {variant === "compact" ? (
        <ul className="flex flex-col divide-y divide-outline-variant">
          {keys.map((k) => (
            <li key={k.id} className="flex items-center gap-3 py-2 text-sm">
              <span className="min-w-0 flex-1">
                <span className="block truncate font-semibold text-on-surface">{k.name}</span>
                <span className="block font-mono text-xs text-on-surface-variant">
                  {k.key_prefix}… · {uses(k)}
                  {k.overlay_name ? ` · ${t("devices.enroll.overlayTag", { name: k.overlay_name })}` : ""}
                </span>
              </span>
              {status(k)}
              {revokeButton(k)}
            </li>
          ))}
        </ul>
      ) : (
        <div className="overflow-x-auto rounded-m3-lg bg-surface-1">
          <table className="w-full min-w-[760px] border-separate border-spacing-0 text-sm">
            <thead>
              <tr className="text-left text-xs font-bold text-on-surface-variant">
                {(["name", "key", "uses", "groups", "network", "expires", "status"] as const).map((c) => (
                  <th key={c} scope="col" className="border-b border-outline-variant px-4 py-3">{t(`enrollmentKeys.columns.${c}`)}</th>
                ))}
                <th scope="col" className="border-b border-outline-variant px-4 py-3"><span className="sr-only">{t("enrollmentKeys.columns.actions")}</span></th>
              </tr>
            </thead>
            <tbody>
              {keys.map((k) => (
                <tr key={k.id} className="[&>td]:border-b [&>td]:border-outline-variant last:[&>td]:border-0">
                  <td className="px-4 py-3 font-semibold text-on-surface">{k.name}</td>
                  <td className="px-4 py-3 font-mono text-xs text-on-surface-variant">{k.key_prefix}…</td>
                  <td className="px-4 py-3 whitespace-nowrap text-on-surface">{uses(k)}</td>
                  <td className="px-4 py-3 text-on-surface">{k.group_ids.length ? k.group_ids.map(groupName).join(", ") : "—"}</td>
                  <td className="px-4 py-3 text-on-surface">{k.overlay_name ?? t("enrollmentKeys.defaultNetwork")}</td>
                  <td className="px-4 py-3 whitespace-nowrap text-on-surface">{date(k.expires_at)}</td>
                  <td className="px-4 py-3">{status(k)}</td>
                  <td className="px-4 py-3 text-right">{revokeButton(k)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <ConfirmDialog
        open={toRevoke !== null}
        danger
        busy={revoke.isPending}
        title={t("devices.enroll.revokeTitle", { name: toRevoke?.name ?? "" })}
        body={t("devices.enroll.revokeBody")}
        action={t("devices.enroll.revoke")}
        onCancel={() => setToRevoke(null)}
        onConfirm={() => toRevoke && revoke.mutate(toRevoke.id)}
      />
    </>
  );
}
