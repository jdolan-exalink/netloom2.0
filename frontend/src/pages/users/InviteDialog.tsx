import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Loader2 } from "lucide-react";
import {
  invitationsApi,
  type InvitationCreate,
  type InviteLanguage,
  type InviteRole,
  type IssuedInvitation,
} from "@/api/invitations";
import type { Group } from "@/api/users";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { copyText } from "@/lib/clipboard";
import { errorDetail, getActiveOrg } from "@/lib/roles";

export const INVITE_ROLES: readonly InviteRole[] = ["user", "viewer", "operator", "admin"];
const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
const selectClass = "mt-1 h-10 w-full rounded-m3-sm border border-outline-variant bg-surface px-3 text-sm text-on-surface";

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  groups: Group[];
  /** Superadmin with several organizations: pick where the person lands (only when viewing all;
   * with an active organization the server uses that one). */
  orgs?: { id: number; name: string }[];
  defaultOrgId?: number;
}

/** Gestión → Personas → "Invitar por email": the form, then the link (shown only once). */
export function InviteDialog({ open, onOpenChange, groups, orgs, defaultOrgId }: Props) {
  const { t, i18n } = useTranslation();
  const qc = useQueryClient();
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<InviteRole>("user");
  const [groupIds, setGroupIds] = useState<number[]>([]);
  const [days, setDays] = useState("7");
  const uiLanguage: InviteLanguage = i18n.language === "en" ? "en" : "es";
  const [language, setLanguage] = useState<InviteLanguage>(uiLanguage);
  const [orgId, setOrgId] = useState<number | undefined>(defaultOrgId);
  const [issued, setIssued] = useState<IssuedInvitation | null>(null);
  // The picker only makes sense when the superadmin looks at every organization.
  const pickOrg = !!orgs && orgs.length > 1 && getActiveOrg() === null;

  useEffect(() => setOrgId(defaultOrgId), [defaultOrgId]);

  const reset = () => {
    setEmail("");
    setRole("user");
    setGroupIds([]);
    setDays("7");
    setLanguage(uiLanguage);
    setOrgId(defaultOrgId);
    setIssued(null);
    create.reset();
  };

  const create = useMutation({
    mutationFn: (data: InvitationCreate) => invitationsApi.create(data).then((r) => r.data),
    onSuccess: (data) => {
      qc.invalidateQueries({ queryKey: ["invitations"] });
      setIssued(data);
    },
  });

  const emailOk = EMAIL_RE.test(email.trim());
  const daysOk = /^\d+$/.test(days) && Number(days) >= 1 && Number(days) <= 30;
  const visibleGroups = groups.filter(
    (g) => g.name !== "All" && (!pickOrg || g.org_id === undefined || g.org_id === orgId),
  );

  const close = (v: boolean) => {
    onOpenChange(v);
    if (!v) reset();
  };

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{issued ? t("invitations.issued.title") : t("invitations.dialog.title")}</DialogTitle>
          {issued
            ? <DialogDescription className="sr-only">{t("invitations.issued.once")}</DialogDescription>
            : <DialogDescription>{t("invitations.dialog.description")}</DialogDescription>}
        </DialogHeader>
        {issued ? (
          <>
            <IssuedLink invitation={issued} showOrg={!!orgs && orgs.length > 1} />
            <DialogFooter>
              <Button onClick={() => close(false)}>{t("invitations.issued.close")}</Button>
            </DialogFooter>
          </>
        ) : (
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              if (!emailOk || !daysOk) return;
              create.mutate({
                email: email.trim(),
                role,
                group_ids: groupIds,
                expires_in_days: Number(days),
                language,
                ...(pickOrg && orgId ? { org_id: orgId } : {}),
              });
            }}
          >
            {pickOrg && orgs && (
              <div>
                <Label htmlFor="invite-org">{t("organizations.field")}</Label>
                <select id="invite-org" className={selectClass} value={orgId ?? ""}
                  onChange={(e) => { setOrgId(Number(e.target.value)); setGroupIds([]); }}>
                  {orgs.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
                </select>
              </div>
            )}
            <div>
              <Label htmlFor="invite-email">{t("invitations.dialog.email")}</Label>
              <Input id="invite-email" type="email" autoComplete="off" value={email} onChange={(e) => setEmail(e.target.value)}
                className="mt-1" aria-invalid={email !== "" && !emailOk} />
            </div>
            <div>
              <Label htmlFor="invite-role">{t("invitations.dialog.role")}</Label>
              <select id="invite-role" className={selectClass} value={role} onChange={(e) => setRole(e.target.value as InviteRole)}>
                {INVITE_ROLES.map((r) => <option key={r} value={r}>{t(`invitations.roles.${r}`)}</option>)}
              </select>
              <p className="mt-1 text-xs text-on-surface-variant">{t(`invitations.roleHints.${role}`)}</p>
            </div>
            <fieldset>
              <legend className="text-sm font-medium text-on-surface">{t("invitations.dialog.groups")}</legend>
              {visibleGroups.length === 0 ? (
                <p className="mt-1 text-xs text-on-surface-variant">{t("invitations.dialog.noGroups")}</p>
              ) : (
                <div className="mt-1 max-h-40 space-y-1 overflow-y-auto">
                  {visibleGroups.map((g) => (
                    <label key={g.id} className="flex min-h-9 cursor-pointer items-center gap-3 rounded-m3-md px-2 hover:bg-surface-2">
                      <Checkbox
                        checked={groupIds.includes(g.id)}
                        onCheckedChange={(c: boolean) => setGroupIds((cur) => (c ? [...cur, g.id] : cur.filter((x) => x !== g.id)))}
                        aria-label={g.name}
                      />
                      <span className="text-sm text-on-surface">{g.name}</span>
                    </label>
                  ))}
                </div>
              )}
            </fieldset>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <Label htmlFor="invite-days">{t("invitations.dialog.expires")}</Label>
                <Input id="invite-days" inputMode="numeric" value={days} className="mt-1" aria-invalid={!daysOk}
                  onChange={(e) => setDays(e.target.value.replace(/\D/g, ""))} />
                <p className="mt-1 text-xs text-on-surface-variant">{t("invitations.dialog.expiresHint")}</p>
              </div>
              <div>
                <Label htmlFor="invite-lang">{t("invitations.dialog.language")}</Label>
                <select id="invite-lang" className={selectClass} value={language} onChange={(e) => setLanguage(e.target.value as InviteLanguage)}>
                  <option value="es">{t("invitations.dialog.languages.es")}</option>
                  <option value="en">{t("invitations.dialog.languages.en")}</option>
                </select>
              </div>
            </div>
            {create.isError && (
              <p role="alert" className="text-sm text-danger">{errorDetail(create.error) ?? t("invitations.dialog.error")}</p>
            )}
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => close(false)}>{t("common.cancel")}</Button>
              <Button type="submit" disabled={!emailOk || !daysOk || create.isPending}>
                {create.isPending && <Loader2 className="mr-2 h-4 w-4 animate-spin" aria-hidden />}
                {t("invitations.dialog.submit")}
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}

/** The link of a just created/resent invitation and whether the email went out. */
/** An SMTP error as the server sends it: org admins only get the code ``email_failed``. */
export function emailErrorText(t: (k: string) => string, error: string | null | undefined): string {
  return error === "email_failed" ? t("invitations.emailFailedGeneric") : (error ?? "");
}

export function IssuedLink({ invitation, showOrg = false }: { invitation: IssuedInvitation; showOrg?: boolean }) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  const status = invitation.email_status;
  const message =
    status === "sent"
      ? t("invitations.issued.sent", { email: invitation.email })
      : status === "failed"
        ? t("invitations.issued.failed", { error: emailErrorText(t, invitation.email_error) })
        : t("invitations.issued.notConfigured", { email: invitation.email });
  return (
    <div className="space-y-3">
      <p role={status === "failed" ? "alert" : "status"} className={status === "failed" ? "text-sm text-danger" : "text-sm text-on-surface"}>
        {message}
      </p>
      {showOrg && invitation.org_name && (
        <p className="text-sm text-on-surface-variant">{t("invitations.issued.org", { org: invitation.org_name })}</p>
      )}
      <div>
        <Label htmlFor="invite-link">{t("invitations.issued.link")}</Label>
        <div className="mt-1 flex gap-2">
          <Input id="invite-link" readOnly value={invitation.invite_url} className="font-mono text-xs" onFocus={(e) => e.currentTarget.select()} />
          <Button
            type="button"
            variant="outline"
            onClick={async () => {
              if (await copyText(invitation.invite_url)) {
                setCopied(true);
                setTimeout(() => setCopied(false), 2000);
              }
            }}
          >
            {copied ? <Check className="mr-1 h-4 w-4" aria-hidden /> : <Copy className="mr-1 h-4 w-4" aria-hidden />}
            {copied ? t("invitations.issued.copied") : t("invitations.issued.copy")}
          </Button>
        </div>
      </div>
      <p className="text-xs text-on-surface-variant">{t("invitations.issued.once")}</p>
    </div>
  );
}
