import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Building, Pencil, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { DEFAULT_ORG_ID, organizationsApi, type Organization } from "@/api/organizations";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { EmptyState, ErrorState, LoadingRows } from "@/components/ui/page-state";
import { errorDetail } from "@/lib/roles";

const field =
  "mt-1 h-10 w-full rounded-m3-sm border border-outline-variant bg-surface px-3 text-sm text-on-surface outline-none focus-visible:ring-2 focus-visible:ring-primary";
const btn =
  "flex min-h-10 items-center gap-1.5 rounded-full px-4 text-sm font-semibold disabled:cursor-not-allowed disabled:opacity-50";

function OrgDialog({ org, open, onClose }: { org: Organization | null; open: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [name, setName] = useState(org?.name ?? "");
  const [slug, setSlug] = useState(org?.slug ?? "");
  const [description, setDescription] = useState(org?.description ?? "");
  const [domains, setDomains] = useState(org?.email_domains ?? "");

  const save = useMutation({
    mutationFn: () => {
      const data = {
        name: name.trim(),
        slug: slug.trim() || undefined,
        description: description.trim() || null,
        email_domains: domains.trim() || null,
      };
      return org ? organizationsApi.update(org.id, data) : organizationsApi.create(data);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["organizations"] });
      onClose();
    },
  });

  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{org ? t("organizations.edit.title") : t("organizations.create.title")}</DialogTitle>
          <DialogDescription>{t("organizations.create.intro")}</DialogDescription>
        </DialogHeader>
        <form
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (name.trim()) save.mutate();
          }}
        >
          <label className="text-sm font-semibold text-on-surface">
            {t("organizations.fields.name")}
            <input className={field} value={name} onChange={(e) => setName(e.target.value)} required maxLength={100} />
          </label>
          <label className="text-sm font-semibold text-on-surface">
            {t("organizations.fields.slug")}
            <input
              className={field}
              value={slug}
              onChange={(e) => setSlug(e.target.value)}
              placeholder={t("organizations.fields.slugHint")}
              maxLength={64}
            />
          </label>
          <label className="text-sm font-semibold text-on-surface">
            {t("organizations.fields.description")}
            <input className={field} value={description} onChange={(e) => setDescription(e.target.value)} maxLength={500} />
          </label>
          <label className="text-sm font-semibold text-on-surface">
            {t("organizations.fields.emailDomains")}
            <input
              className={field}
              value={domains}
              onChange={(e) => setDomains(e.target.value)}
              placeholder={t("organizations.fields.emailDomainsPlaceholder")}
              maxLength={4000}
            />
            <span className="mt-1 block text-xs font-normal text-on-surface-variant">
              {t("organizations.fields.emailDomainsHint")}
            </span>
          </label>
          {save.isError && (
            <p role="alert" className="text-sm text-danger">
              {errorDetail(save.error) ?? t("organizations.errors.save")}
            </p>
          )}
          <div className="mt-2 flex justify-end gap-2">
            <button type="button" onClick={onClose} className={`${btn} border border-outline text-on-surface hover:bg-surface-2`}>
              {t("common.cancel")}
            </button>
            <button type="submit" disabled={!name.trim() || save.isPending} className={`${btn} bg-primary text-on-primary`}>
              {org ? t("organizations.edit.save") : t("organizations.create.submit")}
            </button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Superadmin only: the tenants sharing this NetLoom server. */
export function OrganizationsPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [editing, setEditing] = useState<Organization | null | "new">(null);
  const [deleting, setDeleting] = useState<Organization | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const query = useQuery({
    queryKey: ["organizations"],
    queryFn: () => organizationsApi.list().then((r) => r.data),
  });

  const remove = useMutation({
    mutationFn: (id: number) => organizationsApi.remove(id),
    onSuccess: () => {
      setDeleting(null);
      void qc.invalidateQueries({ queryKey: ["organizations"] });
    },
    onError: (err) => {
      setDeleting(null);
      setDeleteError(errorDetail(err) ?? t("organizations.errors.delete"));
    },
  });

  const th = "px-3 py-3 text-left text-[11px] font-bold uppercase tracking-[0.1em] text-muted-fg";

  return (
    <div className="flex flex-col gap-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-[26px] font-extrabold tracking-tight text-on-surface">{t("organizations.title")}</h1>
          <p className="mt-1.5 max-w-2xl text-sm text-on-surface-variant">{t("organizations.intro")}</p>
        </div>
        <button type="button" onClick={() => setEditing("new")} className={`${btn} bg-primary text-on-primary`}>
          <Plus className="size-4" aria-hidden />
          {t("organizations.create.button")}
        </button>
      </header>

      {deleteError && (
        <div role="alert" className="flex items-start justify-between gap-3 rounded-m3-md bg-danger/10 px-4 py-3 text-sm text-danger">
          <span>{deleteError}</span>
          <button type="button" className="font-semibold underline" onClick={() => setDeleteError(null)}>
            {t("organizations.dismiss")}
          </button>
        </div>
      )}

      {query.isLoading ? (
        <LoadingRows rows={3} />
      ) : query.isError ? (
        <ErrorState onRetry={() => void query.refetch()} />
      ) : (query.data ?? []).length === 0 ? (
        <EmptyState message={t("organizations.empty")} />
      ) : (
        <div className="overflow-x-auto rounded-m3-lg border border-outline-variant">
          <table className="w-full min-w-[640px] border-collapse text-sm">
            <thead>
              <tr className="border-b border-outline-variant">
                <th scope="col" className={`${th} pl-5`}>{t("organizations.fields.name")}</th>
                <th scope="col" className={th}>{t("organizations.fields.slug")}</th>
                <th scope="col" className={th}>{t("organizations.users")}</th>
                <th scope="col" className={th}>{t("organizations.devices")}</th>
                <th scope="col" className={`${th} pr-5 text-right`}>{t("organizations.actions")}</th>
              </tr>
            </thead>
            <tbody>
              {(query.data ?? []).map((org) => (
                <tr key={org.id} className="border-t border-surface-2">
                  <td className="py-3 pr-3 pl-5">
                    <span className="flex items-center gap-2 font-bold text-on-surface">
                      <Building className="size-4 text-on-surface-variant" aria-hidden />
                      {org.name}
                      {org.id === DEFAULT_ORG_ID && (
                        <span className="rounded-full bg-secondary-container px-2 py-0.5 text-[11px] font-bold text-on-secondary-container">
                          {t("organizations.default")}
                        </span>
                      )}
                    </span>
                    {org.description && <span className="mt-0.5 block text-xs text-muted-fg">{org.description}</span>}
                    {org.email_domains && (
                      <span className="mt-0.5 block text-xs text-muted-fg">
                        {t("organizations.domainsLabel", { domains: org.email_domains.split(",").join(", ") })}
                      </span>
                    )}
                  </td>
                  <td className="px-3 font-mono text-xs text-on-surface-variant">{org.slug}</td>
                  <td className="px-3 text-on-surface-variant">{org.user_count}</td>
                  <td className="px-3 text-on-surface-variant">{org.peer_count}</td>
                  <td className="py-2 pr-5 pl-3">
                    <div className="flex justify-end gap-1">
                      <button
                        type="button"
                        aria-label={t("organizations.edit.aria", { name: org.name })}
                        onClick={() => setEditing(org)}
                        className="flex size-9 items-center justify-center rounded-full text-on-surface-variant hover:bg-surface-2"
                      >
                        <Pencil className="size-4" aria-hidden />
                      </button>
                      <button
                        type="button"
                        aria-label={t("organizations.delete.aria", { name: org.name })}
                        disabled={org.id === DEFAULT_ORG_ID}
                        onClick={() => {
                          setDeleteError(null);
                          setDeleting(org);
                        }}
                        className="flex size-9 items-center justify-center rounded-full text-on-surface-variant hover:bg-danger/10 hover:text-danger disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        <Trash2 className="size-4" aria-hidden />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {editing !== null && (
        <OrgDialog
          key={editing === "new" ? "new" : editing.id}
          org={editing === "new" ? null : editing}
          open
          onClose={() => setEditing(null)}
        />
      )}

      <ConfirmDialog
        open={deleting !== null}
        danger
        busy={remove.isPending}
        title={t("organizations.delete.title", { name: deleting?.name ?? "" })}
        body={t("organizations.delete.body")}
        action={t("organizations.delete.confirm")}
        onConfirm={() => deleting && remove.mutate(deleting.id)}
        onCancel={() => setDeleting(null)}
      />
    </div>
  );
}
