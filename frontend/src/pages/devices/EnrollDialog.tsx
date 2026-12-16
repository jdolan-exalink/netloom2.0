import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { enrollmentApi } from "@/api/enrollment";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { CreatedKeyPanel } from "@/pages/enrollment/CreatedKeyPanel";
import { EnrollKeyForm, type CreatedKey } from "@/pages/enrollment/EnrollKeyForm";
import { EnrollKeyList } from "@/pages/enrollment/EnrollKeyList";

export { CopyBlock } from "@/pages/enrollment/InstallTabs";

export function EnrollDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  const [created, setCreated] = useState<CreatedKey | null>(null);
  // Bumped to remount the form with empty fields.
  const [formKey, setFormKey] = useState(0);
  const keys = useQuery({ queryKey: ["enrollment-keys"], queryFn: () => enrollmentApi.list().then((r) => r.data), enabled: open });

  const reset = () => {
    setCreated(null);
    setFormKey((k) => k + 1);
  };
  const close = () => {
    reset();
    onClose();
  };

  return (
    <Dialog open={open} onOpenChange={(v) => !v && close()}>
      <DialogContent className="max-h-[90vh] max-w-2xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{t("devices.enroll.title")}</DialogTitle>
          <DialogDescription>{t("devices.enroll.intro")}</DialogDescription>
        </DialogHeader>

        {created ? (
          <CreatedKeyPanel created={created} onAnother={reset} onDone={close} onNavigate={close} />
        ) : (
          <EnrollKeyForm key={formKey} onCreated={setCreated} onCancel={close} />
        )}

        <section aria-labelledby="enroll-keys-title" className="mt-2 border-t border-outline-variant pt-4">
          <h3 id="enroll-keys-title" className="mb-2 text-sm font-bold text-on-surface">{t("devices.enroll.existing")}</h3>
          <EnrollKeyList keys={keys.data ?? []} variant="compact" />
        </section>
      </DialogContent>
    </Dialog>
  );
}
