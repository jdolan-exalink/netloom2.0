import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Globe, KeyRound, Plus, ShieldCheck, Trash2, UserCheck, UserX, X } from "lucide-react";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Checkbox } from "@/components/ui/checkbox";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { usersApi, type UserDetail } from "@/api/users";
import { cn } from "@/lib/utils";
import { formatDate } from "./format";

export type UserDetailTab = "resumen" | "cuenta" | "accesos";
export type UserDetailAction = "reset" | "toggle" | "groups" | "assignNetwork";

interface Props {
  user: UserDetail;
  tab: UserDetailTab;
  onTabChange: (t: UserDetailTab) => void;
  /** Dialogs and confirmations live on the page, like in Equipos. */
  onAction: (user: UserDetail, action: UserDetailAction) => void;
  embedded?: boolean;
}

function Tile({ label, value, tone }: { label: string; value: string; tone?: string }) {
  return (
    <div className="rounded-m3-md bg-surface p-3">
      <div className="text-[11px] font-bold text-muted-fg">{label}</div>
      <div className={cn("mt-1 truncate text-sm font-extrabold", tone ?? "text-on-surface")}>{value}</div>
    </div>
  );
}

function Section({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="rounded-m3-md border border-outline-variant bg-surface p-3.5">
      <h3 className="text-sm font-bold text-on-surface">{title}</h3>
      {hint && <p className="mt-0.5 mb-3 text-xs text-muted-fg">{hint}</p>}
      <div className={cn(hint ? "" : "mt-2.5")}>{children}</div>
    </div>
  );
}

export function UserPanel({ user, tab, onTabChange, onAction, embedded }: Props) {
  const qc = useQueryClient();
  const [email, setEmail] = useState(user.email ?? "");
  const [isAdmin, setIsAdmin] = useState(user.is_admin);
  const [saveError, setSaveError] = useState("");
  const isRoot = user.username === "admin";

  const networks = useQuery({
    queryKey: ["user-networks", user.id],
    queryFn: () => usersApi.getNetworks(user.id).then((r) => r.data),
  });

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["users"] });
    qc.invalidateQueries({ queryKey: ["user-groups"] });
    qc.invalidateQueries({ queryKey: ["user-networks"] });
  };

  const save = useMutation({
    mutationFn: () => usersApi.update(user.id, { email: email.trim() || undefined, is_admin: isAdmin }),
    onSuccess: () => {
      setSaveError("");
      refresh();
    },
    onError: (err: unknown) => {
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setSaveError(detail ?? "No se pudo guardar la persona");
    },
  });

  const removeGroup = useMutation({
    mutationFn: (groupId: number) => usersApi.removeGroup(user.id, groupId),
    onSuccess: refresh,
  });

  const removeNetwork = useMutation({
    mutationFn: (networkId: number) => usersApi.removeNetwork(user.id, networkId),
    onSuccess: refresh,
  });

  return (
    <section
      aria-label={`Detalle de ${user.username}`}
      className={cn("flex flex-col gap-4", !embedded && "rounded-m3-xl border border-outline-variant bg-surface-1 p-5")}
    >
      {/* ── Hero ─────────────────────────────────────────────────────────── */}
      <div className="flex items-start gap-3">
        <span
          className={cn(
            "flex size-12 shrink-0 items-center justify-center rounded-full text-lg font-extrabold",
            user.is_active ? "bg-primary/15 text-primary" : "bg-surface-2 text-on-surface-variant",
          )}
        >
          {user.username.slice(0, 1).toUpperCase()}
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="truncate text-[22px] font-extrabold text-on-surface">{user.username}</h2>
            <span
              className={cn(
                "rounded-full px-2.5 py-0.5 text-[11px] font-bold",
                user.is_active ? "bg-success/15 text-success" : "bg-warning/15 text-warning",
              )}
            >
              {user.is_active ? "Activo" : "Desactivado"}
            </span>
            {user.is_admin && (
              <span className="inline-flex items-center gap-1 rounded-full bg-secondary-container px-2.5 py-0.5 text-[11px] font-bold text-on-secondary-container">
                <ShieldCheck className="size-3" aria-hidden />
                Admin
              </span>
            )}
            {user.must_change_password && (
              <span className="rounded-full border border-outline-variant px-2.5 py-0.5 text-[11px] font-bold text-on-surface-variant">
                Clave temporal
              </span>
            )}
          </div>
          <p className="mt-1 truncate text-[13px] text-on-surface-variant">
            {user.email || "Sin correo"} · Creada {formatDate(user.created_at)}
          </p>
        </div>
      </div>

      {/* ── Tabs ─────────────────────────────────────────────────────────── */}
      <Tabs value={tab} onValueChange={(v) => onTabChange(v as UserDetailTab)}>
        <TabsList className="w-full justify-start">
          <TabsTrigger value="resumen">Resumen</TabsTrigger>
          <TabsTrigger value="cuenta">Cuenta</TabsTrigger>
          <TabsTrigger value="accesos">Accesos</TabsTrigger>
        </TabsList>

        {/* Resumen */}
        <TabsContent value="resumen" className="space-y-4">
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <Tile label="Último ingreso" value={formatDate(user.last_login_at)} />
            <Tile
              label="Intentos fallidos"
              value={String(user.failed_login_count)}
              tone={user.failed_login_count > 0 ? "text-warning" : "text-on-surface"}
            />
            <Tile label="Fuente" value={user.auth_source === "ad" ? "Active Directory" : "Local"} />
            <Tile label="Clave" value={user.must_change_password ? "Temporal" : "Definida"} />
          </div>

          <div>
            <h3 className="text-sm font-bold text-on-surface">Grupos de acceso</h3>
            <p className="mt-0.5 mb-2 text-xs text-muted-fg">
              Los grupos definen a qué redes llegan los equipos de esta persona.
            </p>
            <div className="flex flex-wrap gap-1.5">
              {user.groups.length === 0 ? (
                <span className="text-xs text-muted-fg">Sin grupos: sin acceso cuando el firewall está activo.</span>
              ) : (
                user.groups.map((g) => (
                  <span key={g.id} className="rounded-full bg-secondary-container px-2.5 py-1 text-xs font-semibold text-on-secondary-container">
                    {g.name}
                  </span>
                ))
              )}
            </div>
          </div>

          <div>
            <h3 className="text-sm font-bold text-on-surface">Redes asignadas directamente</h3>
            <p className="mt-0.5 mb-2 text-xs text-muted-fg">
              Tienen prioridad sobre las reglas de sus grupos.
            </p>
            {networks.isLoading ? (
              <p className="text-sm text-muted-fg">Calculando…</p>
            ) : (networks.data ?? []).length === 0 ? (
              <p className="rounded-m3-md bg-surface-2 p-3 text-sm text-on-surface-variant">
                Ninguna: el acceso viene de sus grupos y de las políticas.
              </p>
            ) : (
              <ul className="flex flex-col gap-1.5">
                {(networks.data ?? []).map((a) => (
                  <li key={a.id} className="flex items-center justify-between gap-2 rounded-m3-md bg-surface-2 px-3 py-2.5 text-[13px]">
                    <span className="flex items-center gap-2">
                      <span className={cn("size-2.5 rounded-full", a.action === "allow" ? "bg-success" : "bg-danger")} aria-hidden />
                      <strong className="font-semibold text-on-surface">{a.network_name}</strong>
                      <code className="font-mono text-xs text-on-surface-variant">{a.subnet}</code>
                    </span>
                    <span className="text-xs text-on-surface-variant">{a.action === "allow" ? "Permitir" : "Denegar"}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </TabsContent>

        {/* Cuenta */}
        <TabsContent value="cuenta" className="space-y-3">
          <Section title="Datos de la cuenta">
            <div className="space-y-3">
              <div>
                <Label htmlFor="user-email" className="text-xs">Correo</Label>
                <Input
                  id="user-email"
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="persona@empresa.com"
                  className="mt-1"
                />
              </div>
              <div className="flex items-center gap-2">
                <Checkbox
                  id="user-admin"
                  checked={isAdmin}
                  onCheckedChange={(v) => setIsAdmin(v === true)}
                  disabled={isRoot}
                />
                <Label htmlFor="user-admin" className={cn("text-sm", isRoot && "opacity-50")}>
                  Administrador (puede gestionar personas, grupos y firewall)
                </Label>
              </div>
              {saveError && <p role="alert" className="text-sm text-danger">{saveError}</p>}
              <div className="flex justify-end">
                <Button
                  onClick={() => save.mutate()}
                  disabled={save.isPending}
                  className="rounded-full"
                >
                  {save.isPending ? "Guardando…" : "Guardar cambios"}
                </Button>
              </div>
            </div>
          </Section>

          <Section
            title="Estado de la cuenta"
            hint="Desactivar no borra nada: la persona y sus equipos se conservan, pero no puede iniciar sesión y sus dispositivos quedan apagados."
          >
            <div className="flex flex-wrap gap-2">
              <Button
                variant={user.is_active ? "destructive" : "outline"}
                disabled={isRoot}
                onClick={() => onAction(user, "toggle")}
                className="rounded-full"
              >
                {user.is_active ? <UserX className="mr-2 size-4" aria-hidden /> : <UserCheck className="mr-2 size-4" aria-hidden />}
                {user.is_active ? "Desactivar cuenta" : "Activar cuenta"}
              </Button>
              <Button variant="outline" onClick={() => onAction(user, "reset")} className="rounded-full">
                <KeyRound className="mr-2 size-4" aria-hidden />
                Restablecer contraseña
              </Button>
            </div>
            {isRoot && (
              <p className="mt-2 text-xs text-muted-fg">La cuenta principal no se puede desactivar.</p>
            )}
          </Section>
        </TabsContent>

        {/* Accesos */}
        <TabsContent value="accesos" className="space-y-3">
          <Section title="Grupos" hint="Los grupos definen a qué redes llega esta persona y sus equipos.">
            <div className="mb-3 flex flex-wrap gap-1.5">
              {user.groups.length === 0 ? (
                <span className="text-xs text-muted-fg">Sin grupos todavía.</span>
              ) : (
                user.groups.map((g) => (
                  <span key={g.id} className="inline-flex items-center gap-1.5 rounded-full bg-secondary-container px-2.5 py-1 text-xs font-semibold text-on-secondary-container">
                    {g.name}
                    <button
                      type="button"
                      aria-label={`Quitar ${g.name}`}
                      onClick={() => removeGroup.mutate(g.id)}
                      disabled={removeGroup.isPending}
                      className="rounded-full p-0.5 hover:bg-black/10 disabled:opacity-50"
                    >
                      <X className="size-3" aria-hidden />
                    </button>
                  </span>
                ))
              )}
            </div>
            <Button variant="outline" size="sm" onClick={() => onAction(user, "groups")} className="rounded-full">
              <Plus className="mr-1.5 size-4" aria-hidden />
              Gestionar grupos
            </Button>
          </Section>

          <Section
            title="Redes asignadas"
            hint="Accesos puntuales por red, con prioridad sobre las reglas de los grupos."
          >
            {networks.isLoading ? (
              <p className="text-sm text-muted-fg">Calculando…</p>
            ) : (networks.data ?? []).length === 0 ? (
              <p className="mb-3 text-sm text-on-surface-variant">
                Ninguna red asignada directamente — el acceso lo dan los grupos y las políticas.
              </p>
            ) : (
              <ul className="mb-3 flex flex-col gap-1.5">
                {(networks.data ?? []).map((a) => (
                  <li key={a.id} className="flex items-center gap-2 rounded-m3-md bg-surface-2 px-3 py-2.5 text-[13px]">
                    <Globe className="size-4 shrink-0 text-on-surface-variant" aria-hidden />
                    <strong className="font-semibold text-on-surface">{a.network_name}</strong>
                    <code className="font-mono text-xs text-on-surface-variant">{a.subnet}</code>
                    <Badge variant={a.action === "allow" ? "default" : "destructive"} className="ml-auto text-[10px]">
                      {a.action === "allow" ? "Permitir" : "Denegar"}
                    </Badge>
                    <button
                      type="button"
                      aria-label={`Quitar ${a.network_name}`}
                      onClick={() => removeNetwork.mutate(a.network_id)}
                      disabled={removeNetwork.isPending}
                      className="rounded-full p-1 text-on-surface-variant hover:bg-danger/10 hover:text-danger disabled:opacity-50"
                    >
                      <Trash2 className="size-3.5" aria-hidden />
                    </button>
                  </li>
                ))}
              </ul>
            )}
            <Button variant="outline" size="sm" onClick={() => onAction(user, "assignNetwork")} className="rounded-full">
              <Plus className="mr-1.5 size-4" aria-hidden />
              Asignar red
            </Button>
          </Section>
        </TabsContent>
      </Tabs>
    </section>
  );
}
