import { CircleUser, Lock, Network } from "lucide-react";
import { useMemo, useState } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useAuth } from "@/contexts/AuthContext";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { versionApi } from "@/api/version";

type FormData = { username: string; password: string };

const LAST_USER_KEY = "netloom.lastUser";

function readLastUser(): string {
  try {
    return localStorage.getItem(LAST_USER_KEY) ?? "";
  } catch {
    return "";
  }
}

function writeLastUser(value: string) {
  try {
    if (value) localStorage.setItem(LAST_USER_KEY, value);
  } catch {
    /* storage blocked: the name just isn't remembered */
  }
}

export function LoginForm() {
  const { t } = useTranslation();
  const { login } = useAuth();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const lastUser = useMemo(readLastUser, []);

  const { data: version } = useQuery({
    queryKey: ["version"],
    queryFn: () => versionApi.get().then((r) => r.data),
    staleTime: Infinity,
  });

  const schema = useMemo(
    () =>
      z.object({
        username: z.string().min(1, t("login.usernameRequired")),
        password: z.string().min(1, t("login.passwordRequired")),
      }),
    [t],
  );

  const { register, handleSubmit, formState: { errors, isSubmitting } } = useForm<FormData>({
    resolver: zodResolver(schema),
    defaultValues: { username: lastUser, password: "" },
  });

  const onSubmit = async (data: FormData) => {
    setError(null);
    try {
      // One calm path: the server tries AD first and falls back to local.
      const user = await login(data.username.trim(), data.password, "auto");
      writeLastUser(data.username.trim());
      navigate(user.must_change_password ? "/change-password" : "/", { replace: true });
    } catch (err: any) {
      setError(
        err?.response?.status === 403 ? t("login.notAdmin") : err?.response?.data?.detail ?? t("login.error"),
      );
    }
  };

  return (
    <div className="relative flex min-h-screen flex-col items-center justify-center overflow-hidden bg-surface-dim">
      {/* Background decoration */}
      <div className="pointer-events-none absolute inset-0 z-0">
        <div className="absolute top-[-10%] left-[-10%] h-[40%] w-[40%] rounded-full bg-primary-container opacity-[0.03] blur-[120px]" />
        <div className="absolute right-[-10%] bottom-[-10%] h-[50%] w-[50%] rounded-full bg-success opacity-[0.02] blur-[150px]" />
        <div
          className="absolute inset-0"
          style={{ backgroundImage: "radial-gradient(circle at 2px 2px, rgba(71, 69, 85, 0.05) 1px, transparent 0)", backgroundSize: "40px 40px" }}
        />
      </div>

      {/* Top-right: just the last user, no controls to fiddle with */}
      {lastUser && (
        <div className="absolute top-0 right-0 z-20 p-4">
          <span className="flex max-w-[70vw] items-center gap-1.5 rounded-full border border-outline-variant/40 bg-surface-1/70 px-3 py-1.5 text-xs font-semibold text-on-surface-variant backdrop-blur">
            <CircleUser className="size-3.5 shrink-0 text-primary" aria-hidden />
            <span className="truncate">
              {t("login.lastUser")}: <strong className="font-bold text-on-surface">{lastUser}</strong>
            </span>
          </span>
        </div>
      )}

      {/* Login portal */}
      <div className="z-10 w-full max-w-md px-6">
        <div className="mb-10 text-center">
          <div className="mb-4 inline-flex items-center justify-center">
            <div className="flex size-16 items-center justify-center rounded-xl kinetic-gradient shadow-lg shadow-primary-container/20">
              <Network className="size-9 text-on-primary-container" aria-hidden />
            </div>
          </div>
          <h1 className="font-sans text-4xl font-black tracking-tighter text-on-surface">NETLoom VPN</h1>
          <p className="mt-2 font-sans text-xs uppercase tracking-widest text-muted-fg">WireGuard®</p>
        </div>

        <Card className="relative overflow-hidden rounded-xl border border-outline-variant/15 p-8 glass-panel kinetic-glow">
          <div className="absolute inset-x-0 top-0 h-px bg-linear-to-r from-transparent via-primary/30 to-transparent" />
          <CardHeader className="px-0 pt-0 text-center">
            <CardTitle className="font-sans text-[10px] font-bold tracking-widest text-outline-variant uppercase">
              {t("login.access")}
            </CardTitle>
          </CardHeader>
          <CardContent className="px-0">
            <form onSubmit={handleSubmit(onSubmit)} className="space-y-6">
              <div className="space-y-2">
                <Label
                  htmlFor="username"
                  className="ml-1 block font-sans text-[10px] tracking-widest text-outline-variant uppercase"
                >
                  {t("login.identity")}
                </Label>
                <div className="group relative">
                  <div className="pointer-events-none absolute inset-y-0 left-4 flex items-center text-outline-variant transition-colors group-focus-within:text-primary">
                    <CircleUser className="size-5" aria-hidden />
                  </div>
                  <Input
                    id="username"
                    autoComplete="username"
                    placeholder={t("login.usernamePlaceholder")}
                    className="w-full rounded-lg border border-outline-variant/15 bg-surface-dim py-3.5 pr-4 pl-12 font-sans text-sm text-on-surface placeholder:text-outline-variant focus:border-primary/40 focus:ring-1 focus:ring-primary/40 focus:outline-hidden transition-all duration-200"
                    {...register("username")}
                  />
                </div>
                {errors.username && <p className="ml-1 text-xs text-danger">{errors.username.message}</p>}
              </div>

              <div className="space-y-2">
                <Label
                  htmlFor="password"
                  className="ml-1 block font-sans text-[10px] tracking-widest text-outline-variant uppercase"
                >
                  {t("login.securityKey")}
                </Label>
                <div className="group relative">
                  <div className="pointer-events-none absolute inset-y-0 left-4 flex items-center text-outline-variant transition-colors group-focus-within:text-primary">
                    <Lock className="size-5" aria-hidden />
                  </div>
                  <Input
                    id="password"
                    type="password"
                    autoComplete="current-password"
                    placeholder={t("login.passwordPlaceholder")}
                    className="w-full rounded-lg border border-outline-variant/15 bg-surface-dim py-3.5 pr-4 pl-12 font-sans text-sm text-on-surface placeholder:text-outline-variant focus:border-primary/40 focus:ring-1 focus:ring-primary/40 focus:outline-hidden transition-all duration-200"
                    {...register("password")}
                  />
                </div>
                {errors.password && <p className="ml-1 text-xs text-danger">{errors.password.message}</p>}
              </div>

              {error && (
                <div role="alert" className="rounded-md border border-danger/10 bg-danger-container/10 px-4 py-3 text-sm text-danger">
                  {error}
                </div>
              )}

              <Button
                type="submit"
                disabled={isSubmitting}
                className="flex w-full items-center justify-center gap-2 rounded-lg bg-primary-container px-6 py-4 font-sans text-sm font-bold tracking-tight text-on-primary-container transition-all duration-200 hover:scale-[1.01] active:scale-[0.98] inner-glow"
              >
                {isSubmitting ? t("login.submitting") : t("login.submit")}
              </Button>
            </form>

            <div className="mt-8 border-t border-outline-variant/10 pt-6 text-center">
              <p className="inline-flex items-center gap-2 rounded-full border border-outline-variant/30 px-3 py-1 font-mono text-[11px] text-muted-fg">
                v{version ? version.version : "2.0"}
              </p>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Footer */}
      <footer className="absolute right-0 bottom-6 left-0 flex flex-col items-center gap-3 px-8 opacity-40 md:flex-row md:justify-between">
        <div className="flex items-center gap-3">
          <p className="font-sans text-[10px] tracking-widest text-muted-fg uppercase">{t("login.footer")}</p>
          <div className="size-1 rounded-full bg-outline-variant" />
          <p className="font-sans text-[10px] tracking-widest text-muted-fg uppercase">{t("login.rights")}</p>
        </div>
        <div className="flex items-center gap-1.5 rounded border border-outline-variant/10 bg-surface-2 px-2 py-1">
          <span className="size-1.5 animate-pulse rounded-full bg-success shadow-[0_0_8px_rgba(0,218,243,0.6)]" />
          <span className="font-sans text-[10px] tracking-widest text-success uppercase">{t("login.online")}</span>
        </div>
      </footer>
    </div>
  );
}
