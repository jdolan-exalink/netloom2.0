import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Layers, RefreshCw, Route, Search, TriangleAlert } from "lucide-react";
import { routesApi } from "@/api/routes";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { isAxiosError } from "axios";
import { cn } from "@/lib/utils";

function errorText(error: unknown) {
  return isAxiosError(error) ? String(error.response?.data?.detail ?? error.message) : String(error);
}

const labels: Record<string, string> = {
  active: "Instalada",
  connected: "Conectada",
  missing: "Falta ruta",
  conflict: "Conflicto",
  unconfigured: "Sin gateway",
  disabled: "Deshabilitada",
};

const OK_STATUS = new Set(["active", "connected"]);
const th = "px-3 py-3.5 text-left text-[11px] font-bold uppercase tracking-[0.1em] text-muted-fg";

function Tile({ label, value, tone, icon: Icon }: { label: string; value: number; tone: string; icon: typeof Route }) {
  return (
    <div className="flex items-center gap-3 rounded-m3-xl border border-outline-variant bg-surface-1 px-4 py-3">
      <span className={cn("flex size-10 shrink-0 items-center justify-center rounded-m3-md bg-surface-2", tone)}>
        <Icon className="size-5" aria-hidden />
      </span>
      <span className="min-w-0">
        <span className="block text-[22px] font-extrabold leading-none text-on-surface">{value}</span>
        <span className="mt-1.5 block truncate text-xs font-semibold text-on-surface-variant">{label}</span>
      </span>
    </div>
  );
}

export function RoutesPage() {
  const qc = useQueryClient();
  const [search, setSearch] = useState("");
  const [showLocal, setShowLocal] = useState(false);

  const query = useQuery({
    queryKey: ["routes"],
    queryFn: () => routesApi.list().then((r) => r.data),
    refetchInterval: 15_000,
  });

  const reconcile = useMutation({
    mutationFn: () => routesApi.reconcile(),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["routes"] });
      qc.invalidateQueries({ queryKey: ["peers"] });
    },
    onError: () => qc.invalidateQueries({ queryKey: ["routes"] }),
  });

  const expected = query.data?.expected ?? [];
  const issues = expected.filter((r) => ["missing", "conflict", "unconfigured"].includes(r.status));
  const installed = expected.filter((r) => OK_STATUS.has(r.status)).length;
  const system = (query.data?.routes ?? []).filter(
    (r) =>
      (showLocal || r.table !== "local") &&
      `${r.destination} ${r.gateway ?? ""} ${r.interface ?? ""} ${r.table}`.toLowerCase().includes(search.toLowerCase()),
  );

  return (
    <div className="flex flex-col gap-5">
      {/* ── Summary ────────────────────────────────────────────────────────── */}
      <div role="group" aria-label="Resumen de rutas" className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Tile label="Redes registradas" value={expected.length} tone="text-on-surface" icon={Layers} />
        <Tile label="Instaladas" value={installed} tone="text-success" icon={CheckCircle2} />
        <Tile label="Pendientes" value={issues.length} tone={issues.length ? "text-warning" : "text-on-surface"} icon={AlertTriangle} />
        <Tile label="Rutas en Linux" value={(query.data?.routes ?? []).length} tone="text-primary" icon={Route} />
      </div>

      {/* ── Toolbar ────────────────────────────────────────────────────────── */}
      <div className="flex flex-wrap items-center gap-2.5">
        <p className="text-sm text-on-surface-variant">
          Se compara la configuración con las rutas reales de Linux cada 15 segundos.{" "}
          <Link to="/networks" className="font-semibold text-primary underline">Configurar redes y gateways</Link>
        </p>
        <div className="ml-auto flex gap-2">
          <Button variant="outline" onClick={() => query.refetch()} disabled={query.isFetching} className="rounded-full">
            <RefreshCw className="h-4 w-4" aria-hidden />
            Actualizar
          </Button>
          <Button onClick={() => reconcile.mutate()} disabled={reconcile.isPending} className="rounded-full">
            {reconcile.isPending ? "Aplicando…" : "Reconciliar rutas"}
          </Button>
        </div>
      </div>

      {query.isLoading && <p role="status" className="text-sm text-on-surface-variant">Consultando rutas…</p>}
      {query.error && <p role="alert" className="text-sm text-danger">No se pudieron leer las rutas: {errorText(query.error)}</p>}
      {reconcile.error && <p role="alert" className="text-sm text-danger">{errorText(reconcile.error)}</p>}
      {reconcile.isSuccess && (
        <p role="status" className="flex items-center gap-2 text-sm font-semibold text-success">
          <CheckCircle2 className="h-4 w-4" aria-hidden />
          Reconciliación finalizada. Revisá los estados pendientes.
        </p>
      )}
      {(query.data?.warnings ?? []).map((w) => (
        <p key={w} className="flex items-center gap-2 rounded-m3-md border border-warning/30 bg-warning/5 px-3 py-2 text-sm text-warning">
          <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden />
          {w}
        </p>
      ))}

      {/* ── Expected routes ────────────────────────────────────────────────── */}
      <section className="min-w-0 overflow-hidden rounded-m3-xl border border-outline-variant bg-surface-1">
        <div className="flex items-center justify-between gap-3 border-b border-outline-variant px-5 py-4">
          <div>
            <h2 className="flex items-center gap-2 text-sm font-bold text-on-surface">
              <Route className="h-4 w-4 text-primary" aria-hidden />
              Rutas del servidor
            </h2>
            <p className="mt-0.5 text-xs text-on-surface-variant">
              Las redes con gateway crean su ruta automáticamente.
            </p>
          </div>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[720px] border-collapse text-sm">
            <thead>
              <tr className="border-b border-outline-variant bg-surface-2/40">
                <th scope="col" className={cn(th, "pl-5")}>Red</th>
                <th scope="col" className={th}>Destino</th>
                <th scope="col" className={th}>Gateway</th>
                <th scope="col" className={th}>Interfaz</th>
                <th scope="col" className={cn(th, "pr-5")}>Estado</th>
              </tr>
            </thead>
            <tbody>
              {expected.length === 0 ? (
                <tr>
                  <td colSpan={5} className="px-6 py-10 text-center text-sm text-on-surface-variant">
                    Todavía no hay redes con ruta pendiente.
                  </td>
                </tr>
              ) : (
                expected.map((r) => (
                  <tr key={r.network_id} className="border-t border-surface-2 transition-colors hover:bg-surface-2/60">
                    <td className="py-3 pl-5 pr-3 font-semibold text-on-surface">{r.name}</td>
                    <td className="px-3 font-mono text-[13px] text-on-surface-variant">{r.destination}</td>
                    <td className="px-3 text-[13px] text-on-surface-variant">
                      {r.peer_name ?? r.gateway ?? "Directa / sin definir"}
                    </td>
                    <td className="px-3 font-mono text-[13px] text-on-surface-variant">{r.interface ?? "—"}</td>
                    <td className="py-3 pl-3 pr-5">
                      <Badge
                        title={r.message}
                        variant={OK_STATUS.has(r.status) ? "success" : "warning"}
                        className="text-[11px]"
                      >
                        {labels[r.status]}
                      </Badge>
                      <p className="mt-1 text-xs text-muted-fg">{r.message}</p>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* ── Linux routes ───────────────────────────────────────────────────── */}
      <section className="min-w-0 overflow-hidden rounded-m3-xl border border-outline-variant bg-surface-1">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-outline-variant px-5 py-4">
          <div>
            <h2 className="flex items-center gap-2 text-sm font-bold text-on-surface">
              <TriangleAlert className="h-4 w-4 text-primary" aria-hidden />
              Rutas existentes en Linux
            </h2>
            <p className="mt-0.5 text-xs text-on-surface-variant">
              Incluye rutas de NetLoom, interfaces conectadas, Docker y otros servicios. La reconciliación sólo
              elimina rutas identificadas como propias.
            </p>
          </div>
          <div className="flex items-center gap-4">
            <label className="relative flex items-center">
              <span className="sr-only">Buscar rutas</span>
              <Search className="pointer-events-none absolute left-3 size-4 text-muted-fg" aria-hidden />
              <input
                type="search"
                aria-label="Buscar rutas"
                placeholder="Buscar destino, gateway o interfaz…"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                className="min-h-10 w-64 rounded-full border border-outline-variant bg-surface-dim pr-4 pl-9 text-sm text-on-surface placeholder:text-muted-fg focus:border-primary focus:outline-none"
              />
            </label>
            <label className="flex cursor-pointer items-center gap-2 text-sm text-on-surface-variant">
              <input
                type="checkbox"
                checked={showLocal}
                onChange={(e) => setShowLocal(e.target.checked)}
                className="size-4 accent-(--md-primary)"
              />
              Incluir tabla local
            </label>
          </div>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[760px] border-collapse text-sm">
            <thead>
              <tr className="border-b border-outline-variant bg-surface-2/40">
                {["Destino", "Gateway", "Interfaz", "Tabla", "Protocolo", "Métrica", "Origen"].map((t) => (
                  <th key={t} scope="col" className={cn(th, t === "Destino" && "pl-5")}>{t}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {system.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-6 py-10 text-center text-sm text-on-surface-variant">
                    No hay rutas que coincidan.
                  </td>
                </tr>
              ) : (
                system.map((r, i) => (
                  <tr key={i} className="border-t border-surface-2 transition-colors hover:bg-surface-2/60">
                    <td className="py-3 pl-5 pr-3 font-mono text-[13px] text-on-surface">{r.destination}</td>
                    <td className="px-3 font-mono text-[13px] text-on-surface-variant">{r.gateway ?? "Directa"}</td>
                    <td className="px-3 font-mono text-[13px] text-on-surface-variant">{r.interface ?? r.route_type}</td>
                    <td className="px-3 text-[13px] text-on-surface-variant">{r.table}</td>
                    <td className="px-3 text-[13px] text-on-surface-variant">{r.protocol}</td>
                    <td className="px-3 text-[13px] text-on-surface-variant">{r.metric ?? "—"}</td>
                    <td className="py-3 pl-3 pr-5">
                      {r.managed ? <Badge className="text-[10px]">NetLoom</Badge> : <span className="text-xs text-muted-fg">Sistema / otro servicio</span>}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
