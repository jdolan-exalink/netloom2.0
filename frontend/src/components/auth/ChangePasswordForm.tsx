import { KeyRound } from "lucide-react";
import { useMemo, useState } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useAuth } from "@/contexts/AuthContext";
import { authApi } from "@/api/auth";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

type FormData = {
  current_password: string;
  new_password: string;
  confirm_password: string;
};

export function ChangePasswordForm() {
  const { t } = useTranslation();
  const { refresh, user } = useAuth();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);

  const schema = useMemo(
    () =>
      z
        .object({
          current_password: z.string().min(1, t("changePassword.required")),
          new_password: z.string().min(8, t("changePassword.minLength")),
          confirm_password: z.string().min(1, t("changePassword.required")),
        })
        .refine((d) => d.new_password === d.confirm_password, {
          message: t("changePassword.mismatch"),
          path: ["confirm_password"],
        }),
    [t],
  );

  const { register, handleSubmit, formState: { errors, isSubmitting } } = useForm<FormData>({
    resolver: zodResolver(schema),
  });

  const onSubmit = async (data: FormData) => {
    setError(null);
    try {
      await authApi.changePassword(data.current_password, data.new_password);
      await refresh();
      // Back into the app; the wizard only the first time around.
      navigate(user?.onboarding_completed ? "/" : "/onboarding", { replace: true });
    } catch (err: any) {
      setError(err?.response?.data?.detail ?? t("changePassword.error"));
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-surface-2/40 px-4">
      <Card className="w-full max-w-sm">
        <CardHeader className="text-center">
          <div className="mb-2 flex justify-center">
            <KeyRound className="h-8 w-8 text-primary" aria-hidden />
          </div>
          <CardTitle>{t("changePassword.title")}</CardTitle>
          <CardDescription>{t("changePassword.description")}</CardDescription>
          {user && (
            <p className="mt-1 text-xs text-muted-fg">
              {t("login.identity")}: <strong className="font-semibold text-on-surface">{user.username}</strong>
            </p>
          )}
        </CardHeader>
        <CardContent>
          <form onSubmit={handleSubmit(onSubmit)} className="space-y-4">
            <div className="space-y-1">
              <Label htmlFor="current-password">{t("changePassword.current")}</Label>
              <Input id="current-password" type="password" autoComplete="current-password" {...register("current_password")} />
              {errors.current_password && <p className="text-xs text-danger">{errors.current_password.message}</p>}
            </div>
            <div className="space-y-1">
              <Label htmlFor="new-password">{t("changePassword.new")}</Label>
              <Input id="new-password" type="password" autoComplete="new-password" {...register("new_password")} />
              {errors.new_password && <p className="text-xs text-danger">{errors.new_password.message}</p>}
            </div>
            <div className="space-y-1">
              <Label htmlFor="confirm-password">{t("changePassword.confirm")}</Label>
              <Input id="confirm-password" type="password" autoComplete="new-password" {...register("confirm_password")} />
              {errors.confirm_password && <p className="text-xs text-danger">{errors.confirm_password.message}</p>}
            </div>
            {error && (
              <div role="alert" className="rounded-md bg-danger/10 px-3 py-2 text-sm text-danger">{error}</div>
            )}
            <p className="text-xs text-muted-fg">{t("changePassword.hint")}</p>
            <Button type="submit" className="w-full" disabled={isSubmitting}>
              {isSubmitting ? "…" : t("changePassword.submit")}
            </Button>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}
