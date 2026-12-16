import { Check, Copy } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { installCommand, type AgentPlatform, type InstallInfo } from "@/api/enrollment";
import { cn } from "@/lib/utils";

export function CopyBlock({ label, value, multiline = false }: { label: string; value: string; multiline?: boolean }) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-bold uppercase tracking-wide text-on-surface-variant">{label}</span>
        <button
          type="button"
          onClick={() => {
            void navigator.clipboard?.writeText(value);
            setCopied(true);
            setTimeout(() => setCopied(false), 1500);
          }}
          className="flex min-h-9 items-center gap-1.5 rounded-full border border-outline px-3 text-xs font-semibold text-on-surface hover:bg-surface-2"
        >
          {copied ? <Check className="size-3.5" aria-hidden /> : <Copy className="size-3.5" aria-hidden />}
          {copied ? t("devices.enroll.copied") : t("devices.enroll.copy")}
        </button>
      </div>
      <pre
        aria-label={label}
        className={cn(
          "overflow-x-auto rounded-m3-md bg-surface-dim px-3 py-2.5 font-mono text-xs text-on-surface",
          multiline ? "max-h-64 whitespace-pre" : "whitespace-nowrap",
        )}
      >
        {value}
      </pre>
    </div>
  );
}

type PlatformTab = AgentPlatform | "phone";
const PLATFORMS: PlatformTab[] = ["linux", "windows", "macos", "phone"];
export const NO_INFO: InstallInfo = { client_api_url: null, cert_sha256: null, spki_pin: null };
const LABEL: Record<AgentPlatform, string> = {
  linux: "devices.enroll.scriptLabel",
  windows: "devices.enroll.scriptLabelWindows",
  macos: "devices.enroll.scriptLabelMacos",
};
const HINT: Record<AgentPlatform, string> = {
  linux: "devices.enroll.scriptHint",
  windows: "devices.enroll.scriptHintWindows",
  macos: "devices.enroll.scriptHintMacos",
};

/** Install command per operating system; phones get the QR route (there is no mobile agent). */
export function InstallTabs({ info, enrollKey }: { info: InstallInfo; enrollKey: string }) {
  const { t } = useTranslation();
  const [tab, setTab] = useState<PlatformTab>("linux");
  let command: string | null = null;
  let unsafe = false;
  if (tab !== "phone") {
    try {
      command = installCommand(tab, info, enrollKey, window.location.hostname);
    } catch {
      unsafe = true;
    }
  }
  return (
    <div className="flex flex-col gap-3">
      <div role="tablist" aria-label={t("devices.enroll.platformsLabel")} className="flex flex-wrap gap-2">
        {PLATFORMS.map((p) => (
          <button
            key={p}
            type="button"
            role="tab"
            id={`enroll-tab-${p}`}
            aria-selected={tab === p}
            aria-controls="enroll-tabpanel"
            onClick={() => setTab(p)}
            className={cn(
              "min-h-9 rounded-full border px-4 text-xs font-semibold",
              tab === p ? "border-primary bg-primary/15 text-primary" : "border-outline text-on-surface hover:bg-surface-2",
            )}
          >
            {t(`devices.enroll.platforms.${p}`)}
          </button>
        ))}
      </div>
      <div role="tabpanel" id="enroll-tabpanel" aria-labelledby={`enroll-tab-${tab}`} className="flex flex-col gap-2">
        {tab === "phone" ? (
          <p className="rounded-m3-md border border-outline-variant px-4 py-3 text-sm text-on-surface">{t("devices.enroll.phoneHint")}</p>
        ) : unsafe || command === null ? (
          <p role="alert" className="text-sm text-danger">{t("devices.enroll.unsafeValues")}</p>
        ) : (
          <>
            <CopyBlock label={t(LABEL[tab])} value={command} multiline />
            <p className="text-xs text-on-surface-variant">{t(HINT[tab])}</p>
            {tab !== "linux" && <p className="text-xs text-on-surface-variant">{t("devices.enroll.hubOnlyNote")}</p>}
          </>
        )}
      </div>
    </div>
  );
}
