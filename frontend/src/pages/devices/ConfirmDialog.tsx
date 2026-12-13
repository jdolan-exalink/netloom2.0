import { useTranslation } from "react-i18next";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { cn } from "@/lib/utils";

interface Props {
  open: boolean;
  title: string;
  body: string;
  action: string;
  danger?: boolean;
  busy?: boolean;
  /** Extra content under the description: consequences, steps, warnings. */
  children?: React.ReactNode;
  onConfirm: () => void;
  onCancel: () => void;
}

export function ConfirmDialog({
  open,
  title,
  body,
  action,
  danger = false,
  busy = false,
  children,
  onConfirm,
  onCancel,
}: Props) {
  const { t } = useTranslation();
  return (
    <Dialog open={open} onOpenChange={(v) => !v && onCancel()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{body}</DialogDescription>
        </DialogHeader>
        {children}
        <DialogFooter>
          <button
            type="button"
            onClick={onCancel}
            className="min-h-11 rounded-full border border-outline px-5 text-sm font-semibold text-on-surface hover:bg-surface-2"
          >
            {t("devices.confirm.cancel")}
          </button>
          <button
            type="button"
            onClick={onConfirm}
            disabled={busy}
            className={cn(
              "min-h-11 rounded-full px-5 text-sm font-bold disabled:opacity-60",
              danger ? "bg-danger text-surface-dim" : "bg-primary text-on-primary",
            )}
          >
            {action}
          </button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
