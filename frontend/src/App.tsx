import { BrowserRouter, Routes, Route, Navigate } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useQuery } from "@tanstack/react-query";
import { AuthProvider, useAuth } from "@/contexts/AuthContext";
import { ThemeProvider } from "@/contexts/ThemeContext";
import { AppShell } from "@/components/shell/AppShell";
import { LoginForm } from "@/components/auth/LoginForm";
import { ChangePasswordForm } from "@/components/auth/ChangePasswordForm";
import { OnboardingWizard } from "@/components/auth/OnboardingWizard";
import { MfaSetupScreen } from "@/components/auth/MfaSetupScreen";
import { InviteDonePage, InvitePage } from "@/pages/invite/InvitePage";
import { IpGroupsPage } from "@/pages/IpGroupsPage";
import { MapPage } from "@/pages/map/MapPage";
import { AccessPage } from "@/pages/access/AccessPage";
import { DevicesPage } from "@/pages/devices/DevicesPage";
import { RoutesPage } from "@/pages/RoutesPage";
import { SyncPage } from "@/pages/sync/SyncPage";
import { NetworksPage } from "@/pages/networks/NetworksPage";
import { GatewaysPage } from "@/pages/gateways/GatewaysPage";
import { EnrollmentKeysPage } from "@/pages/enrollment/EnrollmentKeysPage";
import { DnsPage } from "@/pages/dns/DnsPage";
import { PosturePage } from "@/pages/posture/PosturePage";
import { IntegrationsPage } from "@/pages/integrations/IntegrationsPage";
import { SiemPage } from "@/pages/siem/SiemPage";
import { OverlaysPage } from "@/pages/overlays/OverlaysPage";
import { UsersPage } from "@/pages/users/UsersPage";
import { GroupsPage } from "@/pages/groups/GroupsPage";
import { PoliciesPage } from "@/pages/PoliciesPage";
import { StatusPage } from "@/pages/settings/StatusPage";
import { ServerPage } from "@/pages/settings/ServerPage";
import { BackupPage } from "@/pages/settings/BackupPage";
import { AdPage } from "@/pages/settings/AdPage";
import { SsoPage } from "@/pages/settings/SsoPage";
import { DiagnosticsPage } from "@/pages/settings/DiagnosticsPage";
import { TokensPage } from "@/pages/settings/TokensPage";
import { OrganizationsPage } from "@/pages/settings/OrganizationsPage";
import { canSeeSystemPages, isSuperadmin } from "@/lib/roles";
import { LogsPage } from "@/pages/LogsPage";
import { DownloadsAdminPage } from "@/pages/downloads/DownloadsAdminPage";
import { DownloadsPublicPage } from "@/pages/downloads/DownloadsPublicPage";
import { systemApi } from "@/api/system";
import { ToastProvider } from "@/components/ui/toast";
import { LoadingRows } from "@/components/ui/page-state";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: 1, staleTime: 30_000 },
  },
});

export function RequireAuth({ children }: { children: React.ReactNode }) {
  const { isAuthenticated, isLoading, user } = useAuth();
  const { data: health } = useQuery({
    queryKey: ["health"],
    queryFn: () => systemApi.health().then((r) => r.data),
    retry: false,
    staleTime: Infinity,
    enabled: isAuthenticated,
  });

  if (isLoading) return <div className="mx-auto mt-24 max-w-md"><LoadingRows rows={3} /></div>;
  if (!isAuthenticated) return <Navigate to="/login" replace />;
  if (user?.must_change_password) return <Navigate to="/change-password" replace />;
  // Same idea for a required second factor the account doesn't have yet.
  if (user?.mfa_setup_required) return <Navigate to="/mfa-setup" replace />;
  
  const isSystemReady = health?.is_initialized ?? true;
  if (!isSystemReady) {
    return <Navigate to="/onboarding" replace />;
  }
  
  return <>{children}</>;
}

/** Global system pages: organization admins (not superadmins) are sent home. */
export function RequireSystem({ children, superadmin = false }: { children: React.ReactNode; superadmin?: boolean }) {
  const { user } = useAuth();
  const ok = superadmin ? isSuperadmin(user) : canSeeSystemPages(user);
  return ok ? <>{children}</> : <Navigate to="/" replace />;
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
      <ToastProvider>
        <AuthProvider>
          <BrowserRouter>
          <Routes>
            <Route path="/login" element={<LoginForm />} />
            <Route path="/change-password" element={<ChangePasswordForm />} />
            <Route path="/onboarding" element={<OnboardingWizard />} />
            <Route path="/mfa-setup" element={<MfaSetupScreen />} />
            {/* Public: accepting an email invitation (docs/INVITACIONES.md). */}
            <Route path="/invite/done" element={<InviteDonePage />} />
            <Route path="/invite/:token" element={<InvitePage />} />
            {/* Public: the app installers (docs/DESCARGAS.md). */}
            <Route path="/descargas" element={<DownloadsPublicPage />} />
            <Route
              element={
                <RequireAuth>
                  <AppShell />
                </RequireAuth>
              }
            >
              <Route path="/" element={<MapPage />} />
              <Route path="/peers" element={<DevicesPage />} />
              <Route path="/peers/:id" element={<DevicesPage />} />
              <Route path="/enrollment-keys" element={<EnrollmentKeysPage />} />
              <Route path="/networks" element={<NetworksPage />} />
              <Route path="/gateways" element={<GatewaysPage />} />
              <Route path="/dns" element={<DnsPage />} />
              <Route path="/overlays" element={<OverlaysPage />} />
              <Route path="/routes" element={<RoutesPage />} />
              <Route path="/sync" element={<SyncPage />} />
              <Route path="/ip-groups" element={<IpGroupsPage />} />
              <Route path="/users" element={<UsersPage />} />
              <Route path="/groups" element={<GroupsPage />} />
              <Route path="/access" element={<AccessPage />} />
              <Route path="/policies" element={<PoliciesPage />} />
              <Route path="/posture" element={<PosturePage />} />
              <Route path="/system" element={<RequireSystem><StatusPage /></RequireSystem>} />
              <Route path="/system/server" element={<RequireSystem><ServerPage /></RequireSystem>} />
              <Route path="/system/backup" element={<RequireSystem><BackupPage /></RequireSystem>} />
              <Route path="/system/ad" element={<RequireSystem><AdPage /></RequireSystem>} />
              <Route path="/system/sso" element={<RequireSystem><SsoPage /></RequireSystem>} />
              <Route path="/system/siem" element={<RequireSystem><SiemPage /></RequireSystem>} />
              <Route path="/system/diagnostics" element={<RequireSystem><DiagnosticsPage /></RequireSystem>} />
              <Route path="/system/organizations" element={<RequireSystem superadmin><OrganizationsPage /></RequireSystem>} />
              <Route path="/system/tokens" element={<TokensPage />} />
              <Route path="/logs" element={<LogsPage />} />
              <Route path="/integrations" element={<RequireSystem><IntegrationsPage /></RequireSystem>} />
              <Route path="/downloads" element={<RequireSystem><DownloadsAdminPage /></RequireSystem>} />
            </Route>
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </BrowserRouter>
      </AuthProvider>
      </ToastProvider>
      </ThemeProvider>
    </QueryClientProvider>
  );
}
