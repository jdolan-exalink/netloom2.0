import { useState } from "react";
import { Eye, Search } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Outlet, useLocation } from "react-router-dom";
import { useAuth } from "@/contexts/AuthContext";
import { navAccessOf, roleOf } from "@/lib/roles";
import { cn } from "@/lib/utils";
import { PHONE_QUERY, useMediaQuery } from "@/lib/useMediaQuery";
import { BottomNav } from "./BottomNav";
import { ContextPanel } from "./ContextPanel";
import { NavRail } from "./NavRail";
import { normalizePath, routeForPath, sectionForPath, visibleSection } from "./nav";
import { OrgSwitcher } from "./OrgSwitcher";
import { UserMenu } from "./UserMenu";
import { NotificationBell } from "./NotificationBell";
import { CommandPalette } from "./CommandPalette";

const COLLAPSE_KEY = "netloom.contextCollapsed";

function readCollapsed(): boolean {
  try {
    return localStorage.getItem(COLLAPSE_KEY) === "1";
  } catch {
    return false;
  }
}

function writeCollapsed(v: boolean): void {
  try {
    localStorage.setItem(COLLAPSE_KEY, v ? "1" : "0");
  } catch {
    /* storage blocked */
  }
}

/** OpenVMS-style shell: icon rail, optional context panel, rounded workspace sheet. */
export function AppShell() {
  const { t } = useTranslation();
  const { pathname } = useLocation();
  const { user } = useAuth();
  const readOnly = roleOf(user) === "viewer";
  const phone = useMediaQuery(PHONE_QUERY);
  const [collapsed, setCollapsed] = useState(readCollapsed);
  const access = navAccessOf(user);
  // Organization admins don't get the global system pages in the navigation.
  const section = visibleSection(sectionForPath(pathname), access);
  const route = routeForPath(pathname);
  const path = normalizePath(pathname);
  const hasContext = section.routes.length > 1;

  const toggle = () =>
    setCollapsed((v) => {
      writeCollapsed(!v);
      return !v;
    });

  return (
    <div className={cn("flex min-h-dvh bg-surface-dim", phone ? "flex-col" : "flex-row")} data-shell="netloom">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-m3-md focus:bg-surface focus:px-4 focus:py-2 focus:text-sm focus:font-semibold focus:text-on-surface focus:ring-2 focus:ring-primary"
      >
        {t("common.skipToContent")}
      </a>

      <CommandPalette access={access} />
      {!phone && <NavRail active={section} access={access} />}
      {!phone && hasContext && (
        <ContextPanel section={section} pathname={path} variant="sidebar" collapsed={collapsed} onToggle={toggle} />
      )}

      <main
        id="main-content"
        tabIndex={-1}
        className={cn(
          "min-w-0 flex-1 overflow-x-auto bg-surface outline-none",
          phone ? "px-4 pt-4 pb-[calc(4.5rem+env(safe-area-inset-bottom))]" : "m-3 rounded-m3-2xl px-8 pt-6 pb-8",
        )}
      >
        <div className="mb-4 flex items-center justify-end gap-2">
          <button
            type="button"
            onClick={() => window.dispatchEvent(new Event("netloom:palette"))}
            className="flex min-h-11 items-center gap-2 rounded-full border border-outline-variant px-4 text-sm text-on-surface-variant hover:bg-surface-2"
          >
            <Search className="size-4" aria-hidden />
            <span className={cn(phone && "sr-only")}>{t("palette.open")}</span>
          </button>
          {readOnly && (
            <span
              title={t("security.roles.readOnlyHint")}
              className="inline-flex min-h-8 items-center gap-1.5 rounded-full border border-outline-variant bg-surface-2 px-3 text-xs font-bold text-on-surface-variant"
            >
              <Eye className="size-3.5" aria-hidden />
              {t("security.roles.readOnly")}
            </span>
          )}
          <OrgSwitcher />
          {user?.is_admin && <NotificationBell />}
          <UserMenu />
        </div>
        {phone && hasContext && <ContextPanel section={section} pathname={path} variant="pills" />}
        {route?.shellTitle && (
          <header className="mb-5">
            <h1 className="text-[26px] font-extrabold tracking-tight text-on-surface">{t(route.labelKey)}</h1>
            <p className="mt-1.5 max-w-2xl text-sm text-on-surface-variant">{t(route.labelKey.replace("nav.sub.", "nav.intro."))}</p>
          </header>
        )}
        <Outlet />
      </main>

      {phone && <BottomNav active={section} access={access} />}
    </div>
  );
}
