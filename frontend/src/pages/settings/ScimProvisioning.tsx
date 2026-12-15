import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { scimApi } from "@/api/scim";
import { groupsApi } from "@/api/networks";
import { organizationsApi } from "@/api/organizations";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

const SECTION = "rounded-m3-xl border border-outline-variant bg-surface-1 p-6 space-y-4";

function when(iso: string | null): string {
  if (!iso) return "—";
  return new Date(iso.endsWith("Z") ? iso : `${iso}Z`).toLocaleString([], { dateStyle: "short", timeStyle: "short" });
}

/** Settings → SSO → SCIM provisioning: tokens for the identity provider and group links. */
export function ScimProvisioning() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const tokens = useQuery({ queryKey: ["scim-tokens"], queryFn: () => scimApi.listTokens().then((r) => r.data) });
  const groups = useQuery({ queryKey: ["scim-groups"], queryFn: () => scimApi.listGroups().then((r) => r.data) });
  const peerGroups = useQuery({ queryKey: ["groups"], queryFn: () => groupsApi.list().then((r) => r.data) });
  const orgs = useQuery({ queryKey: ["organizations"], queryFn: () => organizationsApi.list().then((r) => r.data) });
  const [name, setName] = useState("");
  const [orgId, setOrgId] = useState(1);
  const [fresh, setFresh] = useState<string | null>(null);

  const create = useMutation({
    mutationFn: () => scimApi.createToken({ name: name.trim(), org_id: orgId }).then((r) => r.data),
    onSuccess: (d) => {
      setFresh(d.token);
      setName("");
      qc.invalidateQueries({ queryKey: ["scim-tokens"] });
    },
  });
  const revoke = useMutation({
    mutationFn: (id: number) => scimApi.revokeToken(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["scim-tokens"] }),
  });
  const link = useMutation({
    mutationFn: ({ id, group }: { id: string; group: number | null }) => scimApi.linkGroup(id, group),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["scim-groups"] }),
  });

  const baseUrl = `${window.location.origin}/api/scim/v2`;
  const live = (tokens.data ?? []).filter((x) => !x.revoked_at);

  return (
    <section className={SECTION} aria-labelledby="scim-title">
      <div>
        <h2 id="scim-title" className="text-lg font-bold text-on-surface">{t("settings.scim.title")}</h2>
        <p className="mt-1 text-sm text-on-surface-variant">{t("settings.scim.desc")}</p>
      </div>
      <p className="text-sm">
        {t("settings.scim.url")} <code className="rounded bg-surface-2 px-2 py-1">{baseUrl}</code>
      </p>

      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (name.trim()) create.mutate();
        }}
      >
        <label className="space-y-1 text-sm">
          <span className="block">{t("settings.scim.tokenName")}</span>
          <Input aria-label={t("settings.scim.tokenNameAria")} value={name} onChange={(e) => setName(e.target.value)}
                 placeholder="Entra ID" className="w-56" />
        </label>
        {(orgs.data?.length ?? 0) > 1 && (
          <label className="space-y-1 text-sm">
            <span className="block">{t("settings.scim.org")}</span>
            <select className="min-h-10 rounded-m3-md border border-outline-variant bg-surface-1 px-2" value={orgId}
                    onChange={(e) => setOrgId(Number(e.target.value))}>
              {orgs.data!.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
            </select>
          </label>
        )}
        <Button type="submit" disabled={create.isPending || !name.trim()}>{t("settings.scim.create")}</Button>
      </form>
      {create.isError && <p role="alert" className="text-xs text-danger">{t("settings.scim.createError")}</p>}
      {fresh && (
        <div role="status" className="rounded-m3-md bg-primary/10 p-3 text-sm">
          <p>{t("settings.scim.onlyOnce")}</p>
          <code className="mt-1 block break-all font-mono">{fresh}</code>
        </div>
      )}

      {live.length > 0 && (
        <table className="w-full text-sm" aria-label={t("settings.scim.tokens")}>
          <thead>
            <tr className="text-left text-on-surface-variant">
              <th className="py-1">{t("settings.scim.colName")}</th>
              <th>{t("settings.scim.org")}</th>
              <th>{t("settings.scim.colPrefix")}</th>
              <th>{t("settings.scim.colLastUsed")}</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {live.map((x) => (
              <tr key={x.id} className="border-t border-outline-variant/40">
                <td className="py-2">{x.name}</td>
                <td>{x.org_name ?? x.org_id}</td>
                <td><code>{x.prefix}…</code></td>
                <td>{when(x.last_used_at)}</td>
                <td className="text-right">
                  <Button variant="outline" size="sm" disabled={revoke.isPending} onClick={() => revoke.mutate(x.id)}
                          aria-label={t("settings.scim.revokeAria", { name: x.name })}>
                    {t("settings.scim.revoke")}
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <div>
        <h3 className="font-semibold text-on-surface">{t("settings.scim.groups")}</h3>
        <p className="text-xs text-on-surface-variant">{t("settings.scim.groupsDesc")}</p>
        {(groups.data?.length ?? 0) === 0 ? (
          <p className="mt-2 text-sm text-on-surface-variant">{t("settings.scim.noGroups")}</p>
        ) : (
          <ul className="mt-2 space-y-2">
            {groups.data!.map((g) => (
              <li key={g.id} className="flex flex-wrap items-center gap-3 text-sm">
                <span className="min-w-40 font-medium">{g.display_name}</span>
                <span className="text-on-surface-variant">{t("settings.scim.members", { count: g.members })}</span>
                <select
                  aria-label={t("settings.scim.linkAria", { name: g.display_name })}
                  className="min-h-10 rounded-m3-md border border-outline-variant bg-surface-1 px-2"
                  value={g.peer_group_id ?? ""}
                  disabled={link.isPending}
                  onChange={(e) => link.mutate({ id: g.id, group: e.target.value ? Number(e.target.value) : null })}
                >
                  <option value="">{t("settings.scim.unlinked")}</option>
                  {(peerGroups.data ?? []).filter((p) => (p.org_id ?? 1) === g.org_id).map((p) => (
                    <option key={p.id} value={p.id}>{p.name}</option>
                  ))}
                </select>
              </li>
            ))}
          </ul>
        )}
        {link.isError && <p role="alert" className="text-xs text-danger">{t("settings.scim.linkError")}</p>}
      </div>
    </section>
  );
}
