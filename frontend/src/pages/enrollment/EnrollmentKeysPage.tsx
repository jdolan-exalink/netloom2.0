import { useQuery } from "@tanstack/react-query";
import { KeyRound } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { enrollmentApi } from "@/api/enrollment";
import { AppDownloadsLink } from "@/pages/downloads/shared";
import { CreatedKeyPanel } from "./CreatedKeyPanel";
import { EnrollKeyForm, type CreatedKey } from "./EnrollKeyForm";
import { EnrollKeyList } from "./EnrollKeyList";

/** Equipos → Claves de alta: keys that join machines without a person (servers, routers, kiosks). */
export function EnrollmentKeysPage() {
  const { t } = useTranslation();
  const [mode, setMode] = useState<"list" | "form" | "created">("list");
  const [created, setCreated] = useState<CreatedKey | null>(null);
  const [formKey, setFormKey] = useState(0);
  const keys = useQuery({ queryKey: ["enrollment-keys"], queryFn: () => enrollmentApi.list().then((r) => r.data) });

  const startForm = () => {
    setCreated(null);
    setFormKey((k) => k + 1);
    setMode("form");
  };

  return (
    <div className="space-y-6 pb-16">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-[26px] font-extrabold tracking-tight text-on-surface">{t("enrollmentKeys.title")}</h1>
          <p className="mt-1.5 max-w-2xl text-sm text-on-surface-variant">{t("enrollmentKeys.intro")}</p>
          <AppDownloadsLink className="mt-1.5 max-w-2xl text-sm text-on-surface-variant" />
        </div>
        {mode === "list" && (
          <button type="button" onClick={startForm} className="flex min-h-11 items-center gap-2 rounded-full bg-primary px-5 text-sm font-bold text-on-primary">
            <KeyRound className="size-4" aria-hidden />
            {t("enrollmentKeys.new")}
          </button>
        )}
      </header>

      {mode !== "list" && (
        <section aria-labelledby="new-key-title" className="max-w-2xl rounded-m3-xl bg-surface-1 p-6">
          <h2 id="new-key-title" className="mb-4 text-lg font-bold text-on-surface">{t("enrollmentKeys.new")}</h2>
          {mode === "created" && created ? (
            <CreatedKeyPanel created={created} onAnother={startForm} onDone={() => setMode("list")} />
          ) : (
            <EnrollKeyForm
              key={formKey}
              onCreated={(k) => {
                setCreated(k);
                setMode("created");
              }}
              onCancel={() => setMode("list")}
            />
          )}
        </section>
      )}

      {keys.isLoading ? (
        <p className="text-sm text-on-surface-variant">{t("common.loading")}</p>
      ) : (
        <EnrollKeyList keys={keys.data ?? []} variant="table" />
      )}
    </div>
  );
}
