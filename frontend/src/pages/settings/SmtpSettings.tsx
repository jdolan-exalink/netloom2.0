import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Mail } from "lucide-react";
import { smtpApi, type SmtpTls, type SmtpUpdate } from "@/api/smtp";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { errorDetail } from "@/lib/roles";
import { cn } from "@/lib/utils";

const DEFAULT_PORT: Record<SmtpTls, number> = { starttls: 587, tls: 465, none: 25 };
const selectClass = "mt-1 h-10 w-full rounded-m3-sm border border-outline-variant bg-surface px-3 text-sm text-on-surface";

/** Ajustes → Servidor → Email (SMTP): optional outgoing mail for invitations. */
export function SmtpSettings() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["smtp"], queryFn: () => smtpApi.get().then((r) => r.data) });
  const [host, setHost] = useState("");
  const [port, setPort] = useState("587");
  const [tls, setTls] = useState<SmtpTls>("starttls");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [from, setFrom] = useState("");
  const [publicUrl, setPublicUrl] = useState("");
  const [testTo, setTestTo] = useState("");
  const [dirty, setDirty] = useState(false);

  useEffect(() => {
    if (data && !dirty) {
      setHost(data.host ?? "");
      setPort(String(data.port));
      setTls(data.tls);
      setUsername(data.username ?? "");
      setFrom(data.from_address ?? "");
      setPublicUrl(data.public_url ?? "");
    }
  }, [data, dirty]);

  const save = useMutation({
    mutationFn: (body: SmtpUpdate) => smtpApi.update(body).then((r) => r.data),
    onSuccess: (res) => {
      qc.setQueryData(["smtp"], res);
      setPassword("");
      setDirty(false);
    },
  });
  const test = useMutation({ mutationFn: () => smtpApi.test(testTo.trim()) });

  const edit = <T,>(set: (v: T) => void) => (v: T) => { set(v); setDirty(true); save.reset(); };
  const portOk = /^\d+$/.test(port) && Number(port) >= 1 && Number(port) <= 65535;
  // The server refuses to send the saved password to another host, account or transport.
  const needsPassword = !!data?.has_password && !password &&
    ((host.trim() || null) !== data.host || (username.trim() || null) !== data.username || tls !== data.tls);

  const submit = (clearPassword = false) => {
    const body: SmtpUpdate = {
      host: host.trim() || null,
      port: Number(port),
      tls,
      username: username.trim() || null,
      from_address: from.trim() || null,
      public_url: publicUrl.trim() || null,
    };
    if (clearPassword) body.password = "";
    else if (password) body.password = password;
    save.mutate(body);
  };

  return (
    <div className="space-y-4 rounded-m3-lg border border-outline-variant p-4">
      <div>
        <h3 className="flex items-center gap-2 text-sm font-bold text-on-surface">
          <Mail className="size-4 text-primary" aria-hidden />
          {t("mail.title")}
        </h3>
        <p className="mt-0.5 text-xs text-on-surface-variant">{t("mail.desc")}</p>
        {data && (
          <p className={cn("mt-1 text-xs font-semibold", data.configured ? "text-success" : "text-on-surface-variant")}>
            {data.configured ? t("mail.configured") : t("mail.notConfigured")}
          </p>
        )}
      </div>
      <form
        className="grid grid-cols-1 gap-3 md:grid-cols-2"
        onSubmit={(e) => { e.preventDefault(); if (portOk) submit(); }}
      >
        <div>
          <Label htmlFor="smtp-host">{t("mail.host")}</Label>
          <Input id="smtp-host" value={host} placeholder="smtp.example.com" className="mt-1" onChange={(e) => edit(setHost)(e.target.value)} />
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div>
            <Label htmlFor="smtp-tls">{t("mail.tls")}</Label>
            <select id="smtp-tls" className={selectClass} value={tls}
              onChange={(e) => {
                const next = e.target.value as SmtpTls;
                edit(setTls)(next);
                if (Object.values(DEFAULT_PORT).includes(Number(port))) setPort(String(DEFAULT_PORT[next]));
              }}>
              {(["starttls", "tls", "none"] as const).map((m) => <option key={m} value={m}>{t(`mail.tlsModes.${m}`)}</option>)}
            </select>
          </div>
          <div>
            <Label htmlFor="smtp-port">{t("mail.port")}</Label>
            <Input id="smtp-port" inputMode="numeric" value={port} aria-invalid={!portOk} className="mt-1"
              onChange={(e) => edit(setPort)(e.target.value.replace(/\D/g, ""))} />
          </div>
        </div>
        <div>
          <Label htmlFor="smtp-user">{t("mail.username")}</Label>
          <Input id="smtp-user" autoComplete="off" value={username} className="mt-1" onChange={(e) => edit(setUsername)(e.target.value)} />
        </div>
        <div>
          <Label htmlFor="smtp-password">{t("mail.password")}</Label>
          <Input id="smtp-password" type="password" autoComplete="new-password" value={password} className="mt-1"
            onChange={(e) => edit(setPassword)(e.target.value)} />
          {needsPassword && <p role="status" className="mt-1 text-xs text-danger">{t("mail.passwordRequired")}</p>}
          {data?.has_password && (
            <p className="mt-1 text-xs text-on-surface-variant">
              {t("mail.passwordSaved")}{" "}
              <button type="button" className="font-semibold text-primary hover:underline" onClick={() => submit(true)}>
                {t("mail.passwordClear")}
              </button>
            </p>
          )}
        </div>
        <div className="md:col-span-2">
          <Label htmlFor="smtp-from">{t("mail.from")}</Label>
          <Input id="smtp-from" value={from} placeholder={t("mail.fromHint")} className="mt-1" onChange={(e) => edit(setFrom)(e.target.value)} />
        </div>
        <div className="md:col-span-2">
          <Label htmlFor="smtp-public-url">{t("mail.publicUrl")}</Label>
          <Input id="smtp-public-url" value={publicUrl} placeholder="https://vpn.example.com" className="mt-1"
            onChange={(e) => edit(setPublicUrl)(e.target.value)} />
          <p className="mt-1 text-xs text-on-surface-variant">{t("mail.publicUrlHint")}</p>
        </div>
        <div className="flex flex-wrap items-center gap-3 md:col-span-2">
          <Button type="submit" size="sm" disabled={!dirty || !portOk || needsPassword || save.isPending}>{t("mail.save")}</Button>
          {save.isSuccess && <span className="text-xs text-on-surface-variant">{t("mail.saved")}</span>}
          {save.isError && (
            <span role="alert" className="text-xs text-danger">
              {t("mail.saveError", { message: errorDetail(save.error) ?? (save.error as Error).message })}
            </span>
          )}
        </div>
      </form>
      <div className="flex flex-wrap items-end gap-3 border-t border-outline-variant/40 pt-3">
        <div className="min-w-56 flex-1">
          <Label htmlFor="smtp-test-to">{t("mail.testTo")}</Label>
          <Input id="smtp-test-to" type="email" value={testTo} className="mt-1" onChange={(e) => { setTestTo(e.target.value); test.reset(); }} />
        </div>
        <Button type="button" size="sm" variant="outline" disabled={!data?.configured || dirty || !testTo.includes("@") || test.isPending}
          onClick={() => test.mutate()}>
          {t("mail.test")}
        </Button>
      </div>
      {test.isSuccess && <p role="status" className="text-xs text-success">{t("mail.testOk")}</p>}
      {test.isError && (
        <p role="alert" className="text-xs text-danger">
          {t("mail.testError", { message: errorDetail(test.error) ?? (test.error as Error).message })}
        </p>
      )}
    </div>
  );
}
