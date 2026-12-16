import { useTranslation } from "react-i18next";
import { useAuth } from "@/contexts/AuthContext";
import { canSeeSystemPages } from "@/lib/roles";
import { PostureSettings } from "@/pages/settings/PostureSettings";
import { SessionExpirySettings } from "@/pages/settings/SessionExpirySettings";
import { GeoIpStatus } from "./GeoIpStatus";
import { PostureChecks } from "./PostureChecks";

/** Acceso → Postura: requirements for people's devices and what failing them means.
 * The global requirements are server-wide (system accounts only); per-rule checks belong to each
 * organization, so its admins manage them here too. */
export function PosturePage() {
  const { t } = useTranslation();
  const { user } = useAuth();
  return (
    <div className="space-y-6 pb-16">
      <header>
        <h1 className="text-[26px] font-extrabold tracking-tight text-on-surface">{t("pages.posture.title")}</h1>
        <p className="mt-1.5 max-w-2xl text-sm text-on-surface-variant">{t("pages.posture.intro")}</p>
      </header>
      {canSeeSystemPages(user) && (
        <>
          <PostureSettings />
          <SessionExpirySettings />
        </>
      )}
      <GeoIpStatus />
      <PostureChecks />
    </div>
  );
}
