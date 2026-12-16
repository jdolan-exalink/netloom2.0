import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Mail, RefreshCw, XCircle } from "lucide-react";
import { invitationsApi, type Invitation, type IssuedInvitation } from "@/api/invitations";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { ConfirmDialog } from "@/pages/devices/ConfirmDialog";
import { errorDetail } from "@/lib/roles";
import { cn } from "@/lib/utils";
import { IssuedLink, emailErrorText } from "./InviteDialog";

/** Server datetimes are naive UTC: read them as UTC. */
export function utcDate(value: string): Date {
  return new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value}Z`);
}

const STATUS_TONE: Record<Invitation["status"], string> = {
  pending: "bg-primary/15 text-primary",
  accepted: "bg-success/15 text-success",
  expired: "bg-surface-3 text-on-surface-variant",
  revoked: "bg-danger/10 text-danger",
};

/** Gestión → Personas: invitations, with resend (new link) and revoke for those not used yet. */
export function InvitationsSection({ canManage, showOrg = false }: { canManage: boolean; showOrg?: boolean }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [showAll, setShowAll] = useState(false);
  const [revoking, setRevoking] = useState<Invitation | null>(null);
  const [issued, setIssued] = useState<IssuedInvitation | null>(null);
  const [error, setError] = useState("");

  const { data: invitations = [] } = useQuery({
    queryKey: ["invitations"],
    queryFn: () => invitationsApi.list().then((r) => r.data),
  });

  const resend = useMutation({
    mutationFn: (id: number) => invitationsApi.resend(id).then((r) => r.data),
    onSuccess: (data) => {
      qc.invalidateQueries({ queryKey: ["invitations"] });
      setIssued(data);
    },
    onError: (err: unknown) => setError(errorDetail(err) ?? t("invitations.errors.resend")),
  });

  const revoke = useMutation({
    mutationFn: (id: number) => invitationsApi.revoke(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["invitations"] });
      setRevoking(null);
    },
    onError: (err: unknown) => {
      setRevoking(null);
      setError(errorDetail(err) ?? t("invitations.errors.revoke"));
    },
  });

  if (invitations.length === 0) return null;
  const shown = showAll ? invitations : invitations.filter((i) => i.status === "pending");

  return (
    <section aria-labelledby="invitations-title" className="rounded-m3-xl border border-outline-variant bg-surface-1 p-5">
      <header className="mb-3 flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 id="invitations-title" className="flex items-center gap-2 text-base font-bold text-on-surface">
            <Mail className="size-4 text-primary" aria-hidden />
            {t("invitations.section.title")}
          </h2>
          <p className="mt-0.5 text-xs text-on-surface-variant">{t("invitations.section.subtitle")}</p>
        </div>
        <button
          type="button"
          onClick={() => setShowAll((v) => !v)}
          className="min-h-9 rounded-full px-3 text-xs font-semibold text-primary hover:bg-surface-2"
        >
          {showAll ? t("invitations.section.showPending") : t("invitations.section.showAll")}
        </button>
      </header>
      {error && <p role="alert" className="mb-2 text-sm text-danger">{error}</p>}
      {shown.length === 0 ? (
        <p className="py-4 text-center text-sm text-on-surface-variant">
          {showAll ? t("invitations.section.empty") : t("invitations.section.noPending")}
        </p>
      ) : (
        <ul className="divide-y divide-outline-variant/40" aria-label={t("invitations.section.title")}>
          {shown.map((inv) => {
            const open = inv.status === "pending" || inv.status === "expired";
            return (
              <li key={inv.id} className="flex flex-wrap items-center gap-x-4 gap-y-1 py-2.5" data-testid={`invitation-${inv.id}`}>
                <div className="min-w-0 flex-1">
                  <div className="truncate text-sm font-semibold text-on-surface">{inv.email}</div>
                  <div className="text-xs text-on-surface-variant">
                    {t(`invitations.roles.${inv.role}`)}
                    {inv.groups.length > 0 && ` · ${inv.groups.map((g) => g.name).join(", ")}`}
                    {showOrg && inv.org_name && ` · ${inv.org_name}`}
                    {inv.created_by_name && ` · ${t("invitations.section.invitedBy")}: ${inv.created_by_name}`}
                  </div>
                  {inv.email_error && open && (
                    <div className="text-xs text-danger">{t("invitations.section.emailFailed", { error: emailErrorText(t, inv.email_error) })}</div>
                  )}
                </div>
                <span className={cn("rounded-full px-2.5 py-0.5 text-[11px] font-bold", STATUS_TONE[inv.status])}>
                  {t(`invitations.status.${inv.status}`)}
                  {inv.status === "accepted" && inv.accepted_username && ` ${t("invitations.section.acceptedAs", { username: inv.accepted_username })}`}
                </span>
                {inv.status === "pending" && (
                  <span className="text-xs text-on-surface-variant">
                    {t("invitations.section.expires")}: {utcDate(inv.expires_at).toLocaleString()}
                  </span>
                )}
                {canManage && open && (
                  <div className="flex gap-1">
                    <Button size="sm" variant="outline" disabled={resend.isPending}
                      onClick={() => { setError(""); resend.mutate(inv.id); }}>
                      <RefreshCw className="mr-1 h-3.5 w-3.5" aria-hidden />
                      {t("invitations.section.resend")}
                    </Button>
                    <Button size="sm" variant="outline" onClick={() => { setError(""); setRevoking(inv); }}>
                      <XCircle className="mr-1 h-3.5 w-3.5" aria-hidden />
                      {t("invitations.section.revoke")}
                    </Button>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}

      <ConfirmDialog
        open={!!revoking}
        danger
        busy={revoke.isPending}
        title={t("invitations.revoke.title", { email: revoking?.email ?? "" })}
        body={t("invitations.revoke.body")}
        action={t("invitations.revoke.confirm")}
        onConfirm={() => revoking && revoke.mutate(revoking.id)}
        onCancel={() => setRevoking(null)}
      />

      <Dialog open={!!issued} onOpenChange={(v) => !v && setIssued(null)}>
        <DialogContent aria-describedby={undefined}>
          <DialogHeader>
            <DialogTitle>{t("invitations.issued.title")}</DialogTitle>
          </DialogHeader>
          {issued && <IssuedLink invitation={issued} showOrg={showOrg} />}
          <DialogFooter>
            <Button onClick={() => setIssued(null)}>{t("invitations.issued.close")}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </section>
  );
}
