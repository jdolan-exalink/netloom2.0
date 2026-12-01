import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { syncApi, type RouterInput, type RouterResult, type SyncItem } from "@/api/sync";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { errorText } from "./errors";

const selectClass = "h-9 w-full rounded-md border border-outline-variant bg-surface-dim px-3 text-sm";

export function RouterDialog({ item, onClose, onSaved }: { item: SyncItem; onClose: () => void; onSaved: () => void }) {
  const existing = item.router;
  const [form, setForm] = useState<RouterInput>({
    vendor: existing?.vendor ?? "mikrotik",
    host: existing?.host ?? "",
    port: existing?.port ?? 22,
    username: existing?.username ?? "",
    auth_method: existing?.auth_method ?? "password",
    interface_name: existing?.interface_name ?? "netloom",
    auto_sync: existing?.auto_sync ?? false,
  });
  const [secret, setSecret] = useState("");
  const [tested, setTested] = useState<RouterResult | null>(null);
  const [savedId, setSavedId] = useState<number | null>(existing?.id ?? null);
  const set = <K extends keyof RouterInput>(key: K, value: RouterInput[K]) => setForm((f) => ({ ...f, [key]: value }));

  const save = useMutation({
    mutationFn: async () => {
      if (savedId !== null) return (await syncApi.updateRouter(savedId, { ...form, secret: secret || null })).data;
      return (await syncApi.createRouter({ ...form, peer_id: item.peer_id, secret })).data;
    },
    onSuccess: (saved) => setSavedId(saved.id),
  });
  const test = useMutation({
    mutationFn: async () => {
      const saved = await save.mutateAsync();
      return (await syncApi.test(saved.id)).data;
    },
    onSuccess: setTested,
  });
  const forget = useMutation({ mutationFn: () => syncApi.forgetHostKey(existing!.id), onSuccess: onSaved });
  const remove = useMutation({ mutationFn: () => syncApi.deleteRouter(existing!.id), onSuccess: onSaved });
  const error = save.error ?? test.error ?? forget.error ?? remove.error;
  const canSave = form.host.trim() && form.username.trim() && form.interface_name.trim() && (savedId !== null || secret);
  const close = () => (savedId !== null ? onSaved() : onClose());

  return (
    <Dialog open onOpenChange={(v) => !v && close()}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>Gestionar «{item.name}» por SSH</DialogTitle>
          <DialogDescription>
            NetLoom se conecta al router para crear el túnel y mantener sus rutas al día. La credencial se guarda cifrada y nunca se vuelve a mostrar.
          </DialogDescription>
        </DialogHeader>
        <form
          className="grid gap-3"
          onSubmit={(e) => { e.preventDefault(); save.mutate(undefined, { onSuccess: onSaved }); }}
        >
          <div className="grid grid-cols-2 gap-3">
            <div className="grid gap-1">
              <Label htmlFor="rt-vendor">Equipo</Label>
              <select id="rt-vendor" className={selectClass} value={form.vendor} onChange={(e) => set("vendor", e.target.value as RouterInput["vendor"])}>
                <option value="mikrotik">MikroTik (RouterOS 7)</option>
                <option value="opnsense">OPNsense (24.1+)</option>
              </select>
            </div>
            <div className="grid gap-1">
              <Label htmlFor="rt-iface">{form.vendor === "opnsense" ? "Nombre de la instancia" : "Interfaz WireGuard"}</Label>
              <Input id="rt-iface" value={form.interface_name} onChange={(e) => set("interface_name", e.target.value)} />
            </div>
          </div>
          <div className="grid grid-cols-[1fr_6rem] gap-3">
            <div className="grid gap-1">
              <Label htmlFor="rt-host">Dirección SSH</Label>
              <Input id="rt-host" placeholder="192.168.10.1" value={form.host} onChange={(e) => set("host", e.target.value)} />
            </div>
            <div className="grid gap-1">
              <Label htmlFor="rt-port">Puerto</Label>
              <Input id="rt-port" type="number" min={1} max={65535} value={form.port} onChange={(e) => set("port", Number(e.target.value))} />
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div className="grid gap-1">
              <Label htmlFor="rt-user">Usuario</Label>
              <Input id="rt-user" autoComplete="off" value={form.username} onChange={(e) => set("username", e.target.value)} />
            </div>
            <div className="grid gap-1">
              <Label htmlFor="rt-auth">Autenticación</Label>
              <select id="rt-auth" className={selectClass} value={form.auth_method} onChange={(e) => set("auth_method", e.target.value as RouterInput["auth_method"])}>
                <option value="password">Contraseña</option>
                <option value="key">Clave privada SSH</option>
              </select>
            </div>
          </div>
          <div className="grid gap-1">
            <Label htmlFor="rt-secret">{form.auth_method === "key" ? "Clave privada (PEM, sin passphrase)" : "Contraseña"}</Label>
            {form.auth_method === "key"
              ? <textarea id="rt-secret" className="min-h-24 rounded-md border border-outline-variant bg-surface-dim p-2 font-mono text-xs" value={secret} onChange={(e) => setSecret(e.target.value)} placeholder={savedId !== null ? "Guardada. Dejá vacío para conservarla." : "-----BEGIN OPENSSH PRIVATE KEY-----"} />
              : <Input id="rt-secret" type="password" autoComplete="new-password" value={secret} onChange={(e) => setSecret(e.target.value)} placeholder={savedId !== null ? "Guardada. Dejá vacío para conservarla." : ""} />}
          </div>
          <label className="flex items-start gap-2 text-sm">
            <input type="checkbox" className="mt-1" checked={form.auto_sync} onChange={(e) => set("auto_sync", e.target.checked)} />
            <span>Sincronizar automáticamente cuando cambien las redes o los accesos (sólo después del primer despliegue).</span>
          </label>
          {existing?.host_key_fingerprint && (
            <p className="text-xs text-on-surface-variant">
              Huella SSH guardada: <span className="font-mono">{existing.host_key_fingerprint}</span>{" "}
              <button type="button" className="text-primary underline" onClick={() => forget.mutate()}>Olvidar</button>
            </p>
          )}
          {form.vendor === "opnsense" && (
            <p className="text-xs text-on-surface-variant">Usá root o un usuario con shell. Después del despliegue, permití el tráfico en Firewall › Reglas › WireGuard.</p>
          )}
          {tested && <p role={tested.ok ? "status" : "alert"} className={`text-sm ${tested.ok ? "text-green-600" : "text-danger"}`}>{tested.message}</p>}
          {error && <p role="alert" className="text-sm text-danger">{errorText(error)}</p>}
          <DialogFooter className="flex-wrap gap-2">
            {existing && <Button type="button" variant="ghost" className="mr-auto text-danger" onClick={() => remove.mutate()} disabled={remove.isPending}>Dejar de gestionar</Button>}
            <Button type="button" variant="outline" disabled={!canSave || test.isPending} onClick={() => test.mutate()}>{test.isPending ? "Probando…" : "Guardar y probar"}</Button>
            <Button type="submit" disabled={!canSave || save.isPending}>Guardar</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
