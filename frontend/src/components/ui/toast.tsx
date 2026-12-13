import { createContext, useCallback, useContext, useState } from "react";
import * as ToastPrimitive from "@radix-ui/react-toast";
import { X } from "lucide-react";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";

type Tone = "success" | "error" | "info";
interface Toast {
  id: number;
  title: string;
  description?: string;
  tone: Tone;
}
type Notify = (toast: Omit<Toast, "id">) => void;

const ToastContext = createContext<Notify>(() => {});

/** `const toast = useToast(); toast({ tone: "success", title: "…" })` — replaces alert(). */
export function useToast(): Notify {
  return useContext(ToastContext);
}

const TONE: Record<Tone, string> = {
  success: "border-success/40",
  error: "border-danger/50",
  info: "border-outline-variant",
};

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const { t } = useTranslation();
  const [toasts, setToasts] = useState<Toast[]>([]);
  const notify = useCallback<Notify>((toast) => {
    setToasts((list) => [...list, { ...toast, id: Date.now() + Math.random() }]);
  }, []);
  const drop = (id: number) => setToasts((list) => list.filter((x) => x.id !== id));

  return (
    <ToastContext.Provider value={notify}>
      <ToastPrimitive.Provider swipeDirection="right" duration={6000}>
        {children}
        {toasts.map((toast) => (
          <ToastPrimitive.Root
            key={toast.id}
            type={toast.tone === "error" ? "foreground" : "background"}
            duration={toast.tone === "error" ? 10_000 : 6000}
            onOpenChange={(open) => !open && drop(toast.id)}
            className={cn(
              "flex items-start gap-3 rounded-m3-md border bg-surface-1 p-4 text-on-surface shadow-lg",
              TONE[toast.tone],
            )}
          >
            <div className="min-w-0 flex-1">
              <ToastPrimitive.Title className={cn("text-sm font-bold", toast.tone === "error" && "text-danger")}>
                {toast.title}
              </ToastPrimitive.Title>
              {toast.description && (
                <ToastPrimitive.Description className="mt-1 text-sm text-on-surface-variant">
                  {toast.description}
                </ToastPrimitive.Description>
              )}
            </div>
            <ToastPrimitive.Close
              aria-label={t("common.close")}
              className="grid h-8 w-8 place-items-center rounded-full text-on-surface-variant hover:bg-surface-2"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </ToastPrimitive.Close>
          </ToastPrimitive.Root>
        ))}
        <ToastPrimitive.Viewport className="fixed bottom-4 right-4 z-[100] flex w-[min(24rem,calc(100vw-2rem))] flex-col gap-2 outline-none" />
      </ToastPrimitive.Provider>
    </ToastContext.Provider>
  );
}
