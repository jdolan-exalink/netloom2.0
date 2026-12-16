import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Globe } from "lucide-react";
import { postureChecksApi } from "@/api/posture-checks";
import { cn } from "@/lib/utils";

/** Acceso → Postura: is a country database loaded for location checks (docs/CLIENT_API.md). */
export function GeoIpStatus() {
  const { t } = useTranslation();
  const query = useQuery({ queryKey: ["posture-geoip"], queryFn: () => postureChecksApi.geoip().then((r) => r.data) });
  const st = query.data;
  if (!st) return null;
  return (
    <section
      aria-label={t("postureChecks.geoip.title")}
      className={cn(
        "flex items-start gap-3 rounded-xl border p-4 text-sm",
        st.loaded ? "border-outline-variant/40 bg-surface-1" : "border-warning/40 bg-warning/10",
      )}
    >
      <Globe className="mt-0.5 size-5 shrink-0 text-on-surface-variant" aria-hidden />
      <div className="space-y-1">
        <p className="font-semibold text-on-surface">{t("postureChecks.geoip.title")}</p>
        {st.loaded ? (
          <p className="text-on-surface">
            {t("postureChecks.geoip.loaded", { type: st.database_type ?? "?", date: st.build_date ?? "?" })}
          </p>
        ) : (
          <>
            <p className="text-on-surface">{t("postureChecks.geoip.missing")}</p>
            {st.error && <p className="text-on-surface">{t("postureChecks.geoip.broken")}</p>}
            <p className="text-on-surface-variant">
              {st.path ? t("postureChecks.geoip.howTo", { path: st.path }) : t("postureChecks.geoip.askAdmin")}
            </p>
          </>
        )}
      </div>
    </section>
  );
}
