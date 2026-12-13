import { Network } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { cn } from "@/lib/utils";
import { FULL_ACCESS, visibleSections, type NavAccess, type NavSection } from "./nav";

export function NavRail({ active, access = FULL_ACCESS }: { active: NavSection; access?: NavAccess }) {
  const { t } = useTranslation();
  const sections = visibleSections(access);
  return (
    <nav
      aria-label={t("nav.label")}
      data-shell-region="primary-nav"
      className="sticky top-0 flex h-dvh w-(--rail-w) shrink-0 flex-col items-center gap-1.5 overflow-y-auto py-3.5"
    >
      <div className="mb-3 flex size-10 items-center justify-center rounded-m3-md bg-primary text-on-primary" aria-hidden>
        <Network className="size-5" strokeWidth={2.2} />
      </div>
      {sections.map((s, i) => {
        const current = s.id === active.id;
        const Icon = s.icon;
        return (
          <Link
            key={s.id}
            to={s.routes[0].path}
            aria-current={current ? "page" : undefined}
            className={cn(
              "group flex w-15 flex-col items-center gap-1 rounded-m3-md py-1 text-[11px] font-semibold outline-none focus-visible:ring-2 focus-visible:ring-primary",
              current ? "text-on-primary-container" : "text-on-surface-variant hover:text-on-surface",
              i === sections.length - 1 && "mt-auto",
            )}
          >
            <span
              aria-hidden
              className={cn(
                "flex h-8 w-14 items-center justify-center rounded-m3-lg transition-colors",
                current ? "bg-primary-container" : "group-hover:bg-surface-2",
              )}
            >
              <Icon className="size-5" />
            </span>
            {t(s.labelKey)}
          </Link>
        );
      })}
    </nav>
  );
}
