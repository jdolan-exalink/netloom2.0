import { ShieldAlert } from "lucide-react";
import { useState } from "react";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { cn } from "@/lib/utils";

interface Props {
  value: boolean;
  port: number;
  onChange: (enabled: boolean) => void;
}

/** Ajustes: switch for the legacy plain-HTTP client API (default 7771). Insecure: confirm before enabling. */
export function LegacyHttpSwitch({ value, port, onChange }: Props) {
  const [confirming, setConfirming] = useState(false);
  const label = `API HTTP sin cifrar (puerto ${port})`;

  return (
    <div className="flex flex-col gap-2 rounded-m3-lg border border-outline-variant p-4">
      <div className="flex items-center justify-between gap-4">
        <div>
          <div className="text-sm font-bold text-on-surface">{label}</div>
          <p className="mt-0.5 text-xs text-on-surface-variant">
            Solo para migrar clientes 1.x. Todo viaja sin cifrar: usá la API HTTPS del puerto 7772.
          </p>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={value}
          aria-label={label}
          onClick={() => (value ? onChange(false) : setConfirming(true))}
          className={cn(
            "relative inline-flex h-7 w-12 shrink-0 items-center rounded-full transition-colors",
            value ? "bg-danger" : "bg-surface-3",
          )}
        >
          <span className={cn("inline-block size-5 rounded-full bg-white transition-transform", value ? "translate-x-6" : "translate-x-1")} />
        </button>
      </div>
      {value && (
        <p role="alert" className="flex items-start gap-2 rounded-m3-md bg-danger-container px-3 py-2 text-xs font-semibold text-on-surface">
          <ShieldAlert className="mt-0.5 size-4 shrink-0 text-danger" aria-hidden />
          El puerto {port} está activo y sin cifrar. Apagalo cuando termines de migrar los clientes.
        </p>
      )}

      <Dialog open={confirming} onOpenChange={(v) => !v && setConfirming(false)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>¿Activar la API sin cifrar en el puerto {port}?</DialogTitle>
            <DialogDescription>
              Es peligroso: usuario, contraseña, tokens y las claves privadas de WireGuard de los clientes viajan en texto plano y
              cualquiera en la red puede leerlos. Activalo solo mientras migrás clientes 1.x y apagalo después.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <button
              type="button"
              onClick={() => setConfirming(false)}
              className="min-h-11 rounded-full border border-outline px-5 text-sm font-semibold text-on-surface"
            >
              Cancelar
            </button>
            <button
              type="button"
              onClick={() => {
                setConfirming(false);
                onChange(true);
              }}
              className="min-h-11 rounded-full bg-danger px-5 text-sm font-bold text-surface-dim"
            >
              Activar igual
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
