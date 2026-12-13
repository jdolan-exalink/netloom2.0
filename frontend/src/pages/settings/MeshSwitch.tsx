import { cn } from "@/lib/utils";

/** Ajustes: global switch for mesh (direct device-to-device WireGuard links). */
export function MeshSwitch({ value, onChange }: { value: boolean; onChange: (v: boolean) => void }) {
  return (
    <div className="flex items-center justify-between gap-4 rounded-m3-lg border border-outline-variant p-4">
      <div>
        <div className="text-sm font-bold text-on-surface">Modo mesh (P2P)</div>
        <p className="mt-0.5 text-xs text-on-surface-variant">
          Los equipos con el agente NetLoom se conectan directo entre equipos cuando las reglas de Firewall lo permiten en
          los dos sentidos. Si no hay camino directo, el tráfico sigue pasando por el servidor. Los clientes 1.x no cambian.
        </p>
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={value}
        aria-label="Modo mesh (P2P)"
        onClick={() => onChange(!value)}
        className={cn("relative inline-flex h-7 w-12 shrink-0 items-center rounded-full transition-colors", value ? "bg-primary" : "bg-surface-3")}
      >
        <span className={cn("inline-block size-5 rounded-full bg-white transition-transform", value ? "translate-x-6" : "translate-x-1")} />
      </button>
    </div>
  );
}
