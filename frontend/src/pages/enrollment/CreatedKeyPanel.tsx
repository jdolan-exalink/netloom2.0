import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { enrollmentApi } from "@/api/enrollment";
import type { CreatedKey } from "./EnrollKeyForm";
import { CopyBlock, InstallTabs, NO_INFO } from "./InstallTabs";
import { JoinWaiter } from "./JoinWaiter";

/** A key that was just created: shown once, with the install command for each platform. */
export function CreatedKeyPanel({ created, onAnother, onDone, onNavigate }: {
  created: CreatedKey;
  onAnother: () => void;
  onDone: () => void;
  /** The device link was followed (the enroll dialog closes itself). */
  onNavigate?: () => void;
}) {
  const { t } = useTranslation();
  const info = useQuery({ queryKey: ["enrollment-install-info"], queryFn: () => enrollmentApi.installInfo().then((r) => r.data) });
  return (
    <div className="flex flex-col gap-4">
      <p role="status" className="rounded-m3-md border border-warning/40 bg-warning/10 px-4 py-3 text-sm text-on-surface">
        {t("devices.enroll.onceWarning")}
      </p>
      <CopyBlock label={t("devices.enroll.keyLabel")} value={created.key} />
      <InstallTabs info={info.data ?? NO_INFO} enrollKey={created.key} />
      {info.data && !info.data.client_api_url && <p className="text-xs text-danger">{t("devices.enroll.noEndpoint")}</p>}
      <JoinWaiter enrollKey={created} onNavigate={onNavigate} />
      <div className="flex justify-end gap-2">
        <button type="button" onClick={onAnother} className="min-h-11 rounded-full border border-outline px-5 text-sm font-semibold text-on-surface hover:bg-surface-2">
          {t("devices.enroll.another")}
        </button>
        <button type="button" onClick={onDone} className="min-h-11 rounded-full bg-primary px-5 text-sm font-bold text-on-primary">
          {t("devices.enroll.done")}
        </button>
      </div>
    </div>
  );
}
