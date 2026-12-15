import { useTranslation } from "react-i18next";
import { SwitchRow } from "@/pages/settings/MeshSwitch";

/** Ajustes: new devices, and new keys at login, wait for an admin (device approval). */
export function ApprovalSwitch({ value, onChange }: { value: boolean; onChange: (v: boolean) => void }) {
  const { t } = useTranslation();
  return <SwitchRow label={t("settings.approval.label")} desc={t("settings.approval.desc")} value={value} onChange={onChange} />;
}
