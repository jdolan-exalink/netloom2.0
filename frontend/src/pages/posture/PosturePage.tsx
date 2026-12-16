import { useTranslation } from "react-i18next";
import { PostureSettings } from "@/pages/settings/PostureSettings";
import { SessionExpirySettings } from "@/pages/settings/SessionExpirySettings";
import { PostureChecks } from "./PostureChecks";

/** Acceso → Postura: requirements for people's devices and what failing them means. */
export function PosturePage() {
  const { t } = useTranslation();
  return (
    <div className="space-y-6 pb-16">
      <header>
        <h1 className="text-[26px] font-extrabold tracking-tight text-on-surface">{t("pages.posture.title")}</h1>
        <p className="mt-1.5 max-w-2xl text-sm text-on-surface-variant">{t("pages.posture.intro")}</p>
      </header>
      <PostureSettings />
      <SessionExpirySettings />
      <PostureChecks />
    </div>
  );
}
