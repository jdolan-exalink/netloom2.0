import { Coffee, Moon, Sun, type LucideIcon } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useTheme } from "@/contexts/ThemeContext";
import { THEME_IDS, type ThemeId } from "@/lib/theme";
import { cn } from "@/lib/utils";

const THEME_ICON: Record<ThemeId, LucideIcon> = { ristretto: Coffee, dracula: Moon, light: Sun };

export function ThemePicker({ compact = false, className }: { compact?: boolean; className?: string }) {
  const { theme, setTheme } = useTheme();
  const { t } = useTranslation();
  return (
    <div role="radiogroup" aria-label={t("user.theme")} className={cn("grid grid-cols-3 gap-1 rounded-m3-md bg-surface-dim p-1", className)}>
      {THEME_IDS.map((id) => {
        const Icon = THEME_ICON[id];
        const label = t(`theme.${id}`);
        const active = id === theme;
        return (
          <button
            key={id}
            type="button"
            role="radio"
            aria-checked={active}
            aria-label={label}
            onClick={() => setTheme(id)}
            className={cn(
              "flex min-h-11 items-center justify-center gap-1.5 rounded-m3-sm px-2 text-xs font-semibold transition-colors",
              active ? "bg-primary-container text-on-primary-container" : "text-on-surface-variant hover:bg-surface-2",
            )}
          >
            <Icon className="size-3.5" aria-hidden />
            {!compact && <span>{label}</span>}
          </button>
        );
      })}
    </div>
  );
}
