import { useQueryClient } from "@tanstack/react-query";
import { Building } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { getActiveOrg, setActiveOrg } from "@/lib/roles";
import { useOrganizations } from "@/lib/useOrganizations";

/**
 * Superadmin's active organization (sent as X-Netloom-Org on every request).
 * Hidden for everyone else and while only the Default organization exists.
 */
export function OrgSwitcher() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const { orgs, multi } = useOrganizations();
  const [active, setActive] = useState<number | null>(getActiveOrg);

  if (!multi) return null;

  // A stored id that no longer exists means "all".
  const current = active !== null && orgs.some((o) => o.id === active) ? active : null;

  const change = (value: string) => {
    const id = value ? Number(value) : null;
    setActiveOrg(id);
    setActive(id);
    // Every list depends on the organization: refetch everything.
    void qc.invalidateQueries();
  };

  return (
    <label className="flex min-h-11 items-center gap-2 rounded-full border border-outline-variant px-3 text-sm text-on-surface-variant">
      <Building className="size-4" aria-hidden />
      <span className="sr-only">{t("organizations.switcher.label")}</span>
      <select
        aria-label={t("organizations.switcher.label")}
        value={current ?? ""}
        onChange={(e) => change(e.target.value)}
        className="bg-transparent py-2 pr-1 text-sm font-semibold text-on-surface outline-none"
      >
        <option value="">{t("organizations.switcher.all")}</option>
        {orgs.map((o) => (
          <option key={o.id} value={o.id}>{o.name}</option>
        ))}
      </select>
    </label>
  );
}
