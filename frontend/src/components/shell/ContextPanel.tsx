import { PanelLeftClose, PanelLeftOpen } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { cn } from "@/lib/utils";
import type { NavSection } from "./nav";

interface Props {
  section: NavSection;
  pathname: string;
  variant: "sidebar" | "pills";
  collapsed?: boolean;
  onToggle?: () => void;
}

export function ContextPanel({ section, pathname, variant, collapsed = false, onToggle }: Props) {
  const { t } = useTranslation();
  const label = t("nav.context", { section: t(section.labelKey) });

  const links = (pill: boolean) =>
    section.routes.map((rt) => {
      const current = rt.path === pathname;
      return (
        <Link
          key={rt.path}
          to={rt.path}
          aria-current={current ? "page" : undefined}
          className={cn(
            "flex min-h-10 items-center rounded-full px-4 text-sm font-semibold",
            pill && "shrink-0 border",
            current
              ? "border-primary-container bg-primary-container text-on-primary-container"
              : cn("text-on-surface-variant hover:text-on-surface", pill ? "border-outline-variant" : "hover:bg-surface-2"),
          )}
        >
          {t(rt.labelKey)}
        </Link>
      );
    });

  if (variant === "pills") {
    return (
      <nav aria-label={label} className="-mx-1 mb-4 flex gap-2 overflow-x-auto px-1">
        {links(true)}
      </nav>
    );
  }

  return (
    <aside
      data-shell-region="context-sidebar"
      data-collapsed={collapsed}
      className={cn(
        "sticky top-0 flex h-dvh shrink-0 flex-col border-r bg-surface transition-[width] duration-200 motion-reduce:transition-none",
        collapsed ? "w-12 border-transparent" : "w-60 border-outline-variant",
      )}
    >
      <div className={cn("flex items-center px-2 pt-3", collapsed ? "justify-center" : "justify-between pl-4")}>
        {!collapsed && (
          <span className="text-[10px] font-bold uppercase tracking-[0.14em] text-muted-fg">{t(section.labelKey)}</span>
        )}
        <button
          type="button"
          onClick={onToggle}
          aria-label={collapsed ? t("nav.expand") : t("nav.collapse")}
          aria-expanded={!collapsed}
          className="flex size-9 items-center justify-center rounded-m3-sm text-on-surface-variant hover:bg-surface-2"
        >
          {collapsed ? <PanelLeftOpen className="size-4" aria-hidden /> : <PanelLeftClose className="size-4" aria-hidden />}
        </button>
      </div>
      {!collapsed && (
        <nav aria-label={label} className="flex flex-col gap-0.5 px-2 py-3">
          {links(false)}
        </nav>
      )}
    </aside>
  );
}
