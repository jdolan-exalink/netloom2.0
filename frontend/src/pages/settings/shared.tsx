import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Check, Copy, type LucideIcon } from "lucide-react";

// ─── Utilities ──────────────────────────────────────────────────────────────────

export function formatUptime(seconds: number): string {
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const mins = Math.floor((seconds % 3600) / 60);
  if (days > 0) return `${days}d ${hours}h`;
  if (hours > 0) return `${hours}h ${mins}m`;
  return `${mins}m`;
}

// ─── Small reusable pieces ────────────────────────────────────────────────────

export function CopyButton({ value }: { value: string }) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  return (
    <button
      onClick={() => {
        navigator.clipboard.writeText(value);
        setCopied(true);
        setTimeout(() => setCopied(false), 2000);
      }}
      className="p-1 rounded hover:bg-surface-1 text-muted-fg transition-colors"
      title={t("settings.copy")}
    >
      {copied ? <Check className="h-4 w-4 text-on-surface-variant" /> : <Copy className="h-4 w-4" />}
    </button>
  );
}

export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  onConfirm,
  confirmLabel,
  danger = false,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  title: string;
  description: React.ReactNode;
  onConfirm: () => void;
  confirmLabel?: string;
  danger?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription asChild>
            <div className="pt-1 text-sm text-on-surface-variant">{description}</div>
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>{t("common.cancel")}</Button>
          <Button
            variant={danger ? "destructive" : "default"}
            onClick={() => { onConfirm(); onOpenChange(false); }}
          >
            {confirmLabel ?? t("settings.confirm")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

// ─── Donut gauge ──────────────────────────────────────────────────────────────

export function DonutGauge({ percent, colorClass, icon: Icon }: { percent: number; colorClass: string; icon: LucideIcon }) {
  const CIRC = 251.2;
  const dashOffset = CIRC * (1 - Math.min(100, Math.max(0, percent)) / 100);
  return (
    <div className="relative w-24 h-24 shrink-0">
      <svg className="w-full h-full -rotate-90" viewBox="0 0 96 96">
        <circle cx="48" cy="48" r="40" fill="transparent" strokeWidth="8"
          stroke="currentColor" className="text-surface-1" />
        <circle cx="48" cy="48" r="40" fill="transparent" strokeWidth="8"
          stroke="currentColor" strokeDasharray={CIRC} strokeDashoffset={dashOffset}
          strokeLinecap="round"
          className={`transition-all duration-700 ${colorClass}`} />
      </svg>
      <div className="absolute inset-0 flex items-center justify-center">
        <Icon className={`size-8 ${colorClass}`} aria-hidden />
      </div>
    </div>
  );
}

// ─── Sparkline bar chart ──────────────────────────────────────────────────────

export function Sparkline({ data, colorClass }: { data: number[]; colorClass: string }) {
  const BARS = 12;
  const max = Math.max(...data, 1);
  const padded = [...Array(Math.max(0, BARS - data.length)).fill(0), ...data.slice(-BARS)];
  return (
    <div className="flex gap-0.5 items-end h-12 mt-3">
      {padded.map((v, i) => {
        const h = Math.max(3, Math.round((v / max) * 48));
        const opacity = v === 0 ? "opacity-10" : i === padded.length - 1 ? "opacity-100" : "opacity-50";
        return (
          <div
            key={i}
            className={`w-1 rounded-full ${colorClass} ${opacity} transition-all duration-300`}
            style={{ height: h }}
          />
        );
      })}
    </div>
  );
}
