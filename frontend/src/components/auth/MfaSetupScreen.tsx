import { ShieldCheck } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Navigate, useNavigate } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { LoadingRows } from "@/components/ui/page-state";
import { useAuth } from "@/contexts/AuthContext";
import { MfaSetup } from "./MfaSetup";

/** Full-screen, like the forced password change: the server requires MFA and this admin has none. */
export function MfaSetupScreen() {
  const { t } = useTranslation();
  const { user, isLoading, refresh, logout } = useAuth();
  const navigate = useNavigate();

  if (isLoading) return <div className="mx-auto mt-24 max-w-md"><LoadingRows rows={3} /></div>;
  if (!user) return <Navigate to="/login" replace />;
  if (!user.mfa_setup_required) return <Navigate to="/" replace />;

  const done = async () => {
    await refresh();
    navigate("/", { replace: true });
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-surface-2/40 px-4 py-8">
      <Card className="w-full max-w-md">
        <CardHeader className="text-center">
          <div className="mb-2 flex justify-center">
            <ShieldCheck className="h-8 w-8 text-primary" aria-hidden />
          </div>
          <CardTitle>{t("security.mfa.forcedTitle")}</CardTitle>
          <CardDescription>{t("security.mfa.forcedHint")}</CardDescription>
          <p className="mt-1 text-xs text-muted-fg">
            {t("login.identity")}: <strong className="font-semibold text-on-surface">{user.username}</strong>
          </p>
        </CardHeader>
        <CardContent className="space-y-4">
          <MfaSetup onDone={done} />
          <div className="border-t border-outline-variant pt-3 text-center">
            <Button
              type="button"
              variant="ghost"
              onClick={async () => {
                await logout();
                navigate("/login", { replace: true });
              }}
            >
              {t("security.mfa.logout")}
            </Button>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
