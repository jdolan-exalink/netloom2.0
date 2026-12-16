import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { postureChecksApi } from "@/api/posture-checks";

/** The posture checks list, shared by the posture page, the rules editor and the access matrix. */
export function usePostureChecks() {
  return useQuery({ queryKey: ["posture-checks"], queryFn: () => postureChecksApi.list().then((r) => r.data) });
}

interface Props {
  value: number[];
  onChange: (ids: number[]) => void;
  /** Deny rules never require posture: the picker explains it instead. */
  deny?: boolean;
  id?: string;
  /** The rule's organization: only its checks can be required (a superadmin sees every org). */
  orgId?: number;
}

/** "Postura requerida": the posture checks an allow rule requires (a device must pass all). */
export function PostureCheckPicker({ value, onChange, deny = false, id = "posture-picker", orgId }: Props) {
  const { t } = useTranslation();
  const { data: all = [] } = usePostureChecks();
  const checks = orgId === undefined ? all : all.filter((c) => c.org_id === orgId);
  const toggle = (checkId: number, on: boolean) =>
    onChange(on ? [...new Set([...value, checkId])].sort((a, b) => a - b) : value.filter((v) => v !== checkId));

  return (
    <fieldset className="space-y-1.5" aria-describedby={`${id}-hint`}>
      <legend className="text-xs text-on-surface-variant">{t("postureChecks.picker.label")}</legend>
      {deny ? (
        <p id={`${id}-hint`} className="text-xs text-on-surface-variant">{t("postureChecks.picker.denyHint")}</p>
      ) : checks.length === 0 ? (
        <p id={`${id}-hint`} className="text-xs text-on-surface-variant">{t("postureChecks.picker.empty")}</p>
      ) : (
        <>
          <div className="flex flex-wrap gap-x-4">
            {checks.map((c) => (
              <label key={c.id} className="flex min-h-11 cursor-pointer items-center gap-2 text-sm text-on-surface">
                <input type="checkbox" checked={value.includes(c.id)} onChange={(e) => toggle(c.id, e.target.checked)} />
                {c.name}
              </label>
            ))}
          </div>
          <p id={`${id}-hint`} className="text-xs text-on-surface-variant">{t("postureChecks.picker.hint")}</p>
        </>
      )}
    </fieldset>
  );
}

/** Names of the checks behind ids (unknown ids are skipped). */
export function checkNames(ids: number[] | undefined, checks: { id: number; name: string }[]): string[] {
  const byId = new Map(checks.map((c) => [c.id, c.name]));
  return (ids ?? []).map((i) => byId.get(i)).filter((n): n is string => !!n);
}
