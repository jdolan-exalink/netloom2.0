import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Building } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { peersApi } from "@/api/peers";
import { usersApi } from "@/api/users";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { useAuth } from "@/contexts/AuthContext";
import { errorDetail, roleOf } from "@/lib/roles";
import { useOrganizations } from "@/lib/useOrganizations";

interface Props {
  kind: "user" | "peer";
  id: number;
  name: string;
  orgId?: number;
  onMoved?: () => void;
}

/**
 * "Move to organization" (superadmins with the admin role, only with several organizations).
 * Moving a person takes their devices along; the server refuses (409) what it cannot move safely.
 */
export function MoveOrgButton({ kind, id, name, orgId, onMoved }: Props) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const { user } = useAuth();
  const { orgs, multi, superadmin } = useOrganizations();
  const [open, setOpen] = useState(false);
  const [target, setTarget] = useState<number | null>(null);

  const move = useMutation({
    mutationFn: async (org: number): Promise<void> => {
      if (kind === "user") await usersApi.moveOrg(id, org);
      else await peersApi.moveOrg(id, org);
    },
    onSuccess: () => {
      setOpen(false);
      void qc.invalidateQueries();
      onMoved?.();
    },
  });

  if (!superadmin || !multi || roleOf(user) !== "admin") return null;
  const choices = orgs.filter((o) => o.id !== orgId);
  const chosen = choices.find((o) => o.id === target) ?? null;

  return (
    <>
      <Button
        variant="outline"
        className="rounded-full"
        onClick={() => {
          move.reset();
          setTarget(choices[0]?.id ?? null);
          setOpen(true);
        }}
      >
        <Building className="mr-2 size-4" aria-hidden />
        {t("organizations.move.button")}
      </Button>
      <ConfirmDialog
        open={open}
        busy={move.isPending}
        title={t("organizations.move.title", { name })}
        body={t(kind === "user" ? "organizations.move.bodyUser" : "organizations.move.bodyPeer")}
        action={t("organizations.move.confirm", { org: chosen?.name ?? "" })}
        onConfirm={() => target !== null && move.mutate(target)}
        onCancel={() => setOpen(false)}
      >
        <label className="flex flex-col gap-1.5 text-sm font-semibold text-on-surface">
          {t("organizations.move.target")}
          <select
            className="h-10 rounded-m3-sm border border-outline-variant bg-surface px-3 text-sm"
            value={target ?? ""}
            onChange={(e) => setTarget(Number(e.target.value))}
          >
            {choices.map((o) => (
              <option key={o.id} value={o.id}>{o.name}</option>
            ))}
          </select>
        </label>
        <p className="text-xs text-on-surface-variant">{t("organizations.move.overlayNote")}</p>
        {move.isError && (
          <p role="alert" className="text-sm text-danger">
            {errorDetail(move.error) ?? t("organizations.move.error")}
          </p>
        )}
      </ConfirmDialog>
    </>
  );
}
