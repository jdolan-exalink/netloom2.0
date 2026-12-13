import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { systemApi } from "@/api/system";
import { useToast } from "@/components/ui/toast";
import { Button } from "@/components/ui/button";
import { CloudUpload, Download, RefreshCw, TriangleAlert, Upload } from "lucide-react";
import { ConfirmDialog } from "./shared";

// ─── Backups and maintenance ──────────────────────────────────────────────────

export function BackupPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const toast = useToast();
  const [resetOnboardingOpen, setResetOnboardingOpen] = useState(false);
  // On PostgreSQL the panel cannot snapshot the database: backups are done with pg_dump.
  const backupInfo = useQuery({
    queryKey: ["backup-info"],
    queryFn: () => systemApi.backupInfo().then((r) => r.data),
  });
  const backupsUnsupported = backupInfo.data?.supported === false;

  const wgRestart = useMutation({
    mutationFn: () => systemApi.wgRestart(),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["health"] });
      qc.invalidateQueries({ queryKey: ["server-config"] });
    },
  });

  const [rebootDialog, setRebootDialog] = useState(false);
  const [backupDialog, setBackupDialog] = useState(false);
  const [restoreDialog, setRestoreDialog] = useState(false);
  const [restoreFile, setRestoreFile] = useState<File | null>(null);

  const restoreBackup = useMutation({
    mutationFn: async (file: File) => {
      await systemApi.importBackup(file);
    },
    onSuccess: () => {
      setRestoreDialog(false);
      setRestoreFile(null);
      toast({
        tone: "success",
        title: t("settings.backup.restored"),
        description: t("settings.backup.restoredDesc"),
      });
    },
    onError: (err: unknown) => {
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      toast({ tone: "error", title: t("settings.backup.restoreError"), description: detail ?? String(err) });
    },
  });

  return (
    <div className="pb-16 space-y-6">
      <div className="grid grid-cols-1 gap-6">
        {/* Backup & Restore - full width */}
        <section className="bg-surface-1 rounded-xl p-8 border border-outline-variant/10">
          <header className="mb-6">
            <h3 className="text-xl font-bold text-on-surface flex items-center gap-2">
              <CloudUpload className="text-primary " aria-hidden />
              {t("settings.backup.title")}
            </h3>
          </header>

          {backupsUnsupported ? (
            <div className="flex items-start gap-3 p-4 bg-surface-2 rounded-xl" role="note">
              <TriangleAlert className="size-5 text-warning shrink-0 mt-0.5" aria-hidden />
              <div>
                <h4 className="font-bold text-on-surface mb-1">{t("settings.backup.postgresTitle")}</h4>
                <p className="text-sm text-on-surface-variant">{t("settings.backup.postgresDesc")}</p>
              </div>
            </div>
          ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-8">
            {/* Descargar respaldo */}
            <div className="text-center">
              <div className="bg-surface-2 rounded-xl p-6 mb-4">
                <Download className="size-9 text-primary " aria-hidden />
              </div>
              <h4 className="font-bold text-on-surface mb-2">{t("settings.backup.downloadTitle")}</h4>
              <p className="text-sm text-on-surface-variant mb-4">{t("settings.backup.downloadDesc")}</p>
              <Button onClick={() => setBackupDialog(true)} variant="outline">
                {t("settings.backup.download")}
              </Button>
            </div>

            {/* Restaurar copia */}
            <div className="text-center">
              <div className="bg-surface-2 rounded-xl p-6 mb-4">
                <Upload className="size-9 text-success " aria-hidden />
              </div>
              <h4 className="font-bold text-on-surface mb-2">{t("settings.backup.restoreTitle")}</h4>
              <p className="text-sm text-on-surface-variant mb-4">{t("settings.backup.restoreDesc")}</p>
              <label className="inline-flex items-center gap-2 px-4 py-2 bg-success text-on-success text-sm font-bold rounded-full cursor-pointer hover:opacity-90 transition-opacity">
                <span>{t("settings.backup.chooseFile")}</span>
                <input
                  id="restore-file"
                  type="file"
                  accept=".db"
                  className="hidden"
                  onChange={(e) => {
                    const file = e.target.files?.[0];
                    if (file) setRestoreFile(file);
                  }}
                />
              </label>
              {restoreFile && (
                <Button
                  onClick={() => setRestoreDialog(true)}
                  variant="outline"
                  className="ml-2"
                >{t("settings.backup.restore")}</Button>
              )}
              <p className="text-[11px] text-on-surface-variant text-center mt-2">
                {t("settings.backup.restoreHint")}
              </p>
            </div>
          </div>
          )}

          {/* Reiniciar WG */}
          <div className="mt-8 pt-6 border-t border-outline-variant/20">
            <div className="flex items-center justify-between p-4 bg-success/10 rounded-xl">
              <div className="flex items-center gap-3">
                <TriangleAlert className="text-success " aria-hidden />
                <div>
                  <p className="text-xs font-bold text-success uppercase tracking-wide">{t("settings.wg.advanced")}</p>
                  <p className="text-[10px] text-success/80 leading-tight">{t("settings.wg.advancedDesc")}</p>
                </div>
              </div>
              <button
                onClick={() => setRebootDialog(true)}
                disabled={wgRestart.isPending}
                className="px-4 py-2 bg-success text-on-success text-xs font-bold rounded-full hover:opacity-90 transition-opacity disabled:opacity-60"
              >
                {wgRestart.isPending ? "…" : t("settings.wg.restart")}
              </button>
            </div>
            {wgRestart.isSuccess && (
              <p className="text-xs text-on-surface-variant font-medium text-center mt-2">{t("settings.wg.restarted")}</p>
            )}
          </div>
        </section>

        {/* Reiniciar bienvenida */}
        <section className="bg-surface-1 rounded-xl p-8 border border-outline-variant/10">
          <header className="mb-6">
            <h3 className="text-xl font-bold text-on-surface flex items-center gap-2">
              <RefreshCw className="text-primary " aria-hidden />
              {t("settings.onboarding.title")}
            </h3>
          </header>
          <p className="text-sm text-on-surface-variant mb-4">
            {t("settings.onboarding.desc")}
          </p>
          <Button
            variant="outline"
            onClick={() => setResetOnboardingOpen(true)}
          >
            {t("settings.onboarding.button")}
          </Button>
          <ConfirmDialog
            open={resetOnboardingOpen}
            onOpenChange={setResetOnboardingOpen}
            title={t("settings.onboarding.confirmTitle")}
            description={t("settings.onboarding.confirmDesc")}
            confirmLabel={t("settings.onboarding.confirm")}
            danger
            onConfirm={() => {
              systemApi
                .resetOnboarding()
                .then(() => window.location.reload())
                .catch(() => toast({ tone: "error", title: t("settings.onboarding.error") }));
            }}
          />
        </section>
      </div>

      <ConfirmDialog
        open={rebootDialog}
        onOpenChange={setRebootDialog}
        title={t("settings.wg.restartTitle")}
        description={t("settings.wg.restartDesc")}
        onConfirm={() => wgRestart.mutate()}
        confirmLabel={t("settings.wg.restartConfirm")}
        danger
      />

      <ConfirmDialog
        open={backupDialog}
        onOpenChange={setBackupDialog}
        title={t("settings.backup.download")}
        description={t("settings.backup.downloadDialogDesc")}
        onConfirm={() => {
          setBackupDialog(false);
          systemApi.exportBackup();
        }}
        confirmLabel={t("settings.backup.downloadConfirm")}
      />

      <ConfirmDialog
        open={restoreDialog}
        onOpenChange={(v) => {
          setRestoreDialog(v);
          if (!v) setRestoreFile(null);
        }}
        title={t("settings.backup.restoreTitle")}
        description={
          <>
            <span className="text-danger font-bold">{t("settings.backup.restoreWarning")}</span> {t("settings.backup.restoreBody")}
            <br /><br />
            {t("settings.backup.chosenFile")} <code className="font-mono">{restoreFile?.name}</code>
          </>
        }
        onConfirm={() => {
          if (restoreFile) restoreBackup.mutate(restoreFile);
        }}
        confirmLabel={t("settings.backup.restore")}
        danger
      />
    </div>
  );
}
