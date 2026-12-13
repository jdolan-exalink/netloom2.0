import { useTranslation } from "react-i18next";
import { useTheme } from "@/contexts/ThemeContext";
import { THEME_IDS, THEME_PALETTE, type ThemeId } from "@/lib/theme";
import { cn } from "@/lib/utils";

/**
 * Theme switcher shown as the theme's own colour combination instead of its name.
 * The name stays in aria-label/title for screen readers and tests.
 */
export function ThemePicker({ className }: { className?: string }) {
  const { theme, setTheme } = useTheme();
  const { t } = useTranslation();
  return (
    <div
      role="radiogroup"
      aria-label={t("user.theme")}
      className={cn("inline-flex gap-1 rounded-m3-md bg-surface-dim p-1", className)}
    >
      {THEME_IDS.map((id: ThemeId) => {
        const label = t(`theme.${id}`);
        const active = id === theme;
        return (
          <button
            key={id}
            type="button"
            role="radio"
            aria-checked={active}
            aria-label={label}
            title={label}
            onClick={() => setTheme(id)}
            className={cn(
              "flex min-h-11 items-center justify-center rounded-m3-sm px-2.5 transition-all focus-visible:ring-2 focus-visible:ring-primary focus-visible:outline-none",
              active
                ? "bg-primary-container/70 ring-1 ring-primary"
                : "hover:bg-surface-2",
            )}
          >
            <span className="flex -space-x-1.5" aria-hidden>
              {THEME_PALETTE[id].map((color) => (
                <span
                  key={color}
                  className="size-3.5 rounded-full ring-1 ring-black/25"
                  style={{ backgroundColor: color }}
                />
              ))}
            </span>
          </button>
        );
      })}
    </div>
  );
}
