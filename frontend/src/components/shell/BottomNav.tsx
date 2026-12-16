import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { cn } from "@/lib/utils";
import { FULL_ACCESS, visibleSections, type NavAccess, type NavSection } from "./nav";

export function BottomNav({ active, access = FULL_ACCESS }: { active: NavSection; access?: NavAccess }) {
  const { t } = useTranslation();
  const sections = visibleSections(access);
  return (
    <nav
      aria-label={t("nav.label")}
      data-shell-region="bottom-nav"
      style={{ gridTemplateColumns: `repeat(${sections.length}, minmax(0, 1fr))` }}
      className="fixed inset-x-0 bottom-0 z-40 grid border-t border-outline-variant bg-surface pb-[env(safe-area-inset-bottom)]"
    >
      {sections.map((s) => {
        const current = s.id === active.id;
        const Icon = s.icon;
        return (
          <Link
            key={s.id}
            to={s.routes[0].path}
            aria-current={current ? "page" : undefined}
            className={cn(
              "flex min-h-14 flex-col items-center justify-center gap-0.5 text-[10px] font-semibold",
              current ? "text-on-primary-container" : "text-on-surface-variant",
            )}
          >
            <span aria-hidden className={cn("flex h-7 w-11 items-center justify-center rounded-m3-lg", current && "bg-primary-container")}>
              <Icon className="size-[18px]" />
            </span>
            <span className="max-w-full truncate px-0.5">{t(s.labelKey)}</span>
          </Link>
        );
      })}
    </nav>
  );
}
