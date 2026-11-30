import { Coffee, Moon, Sun, type LucideIcon } from "lucide-react";
import { useTheme } from "@/contexts/ThemeContext";
import { THEME_IDS, type ThemeId } from "@/lib/theme";
import { cn } from "@/lib/utils";

const THEME_META: Record<ThemeId, { label: string; icon: LucideIcon }> = {
  ristretto: { label: "Ristretto", icon: Coffee },
  dracula: { label: "Dracula", icon: Moon },
  light: { label: "Claro", icon: Sun },
};

export function ThemePicker({ compact = false, className }: { compact?: boolean; className?: string }) {
  const { theme, setTheme } = useTheme();
  return (
    <div role="radiogroup" aria-label="Tema" className={cn("grid grid-cols-3 gap-1 rounded-m3-md bg-surface-dim p-1", className)}>
      {THEME_IDS.map((id) => {
        const { label, icon: Icon } = THEME_META[id];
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
              "flex min-h-9 items-center justify-center gap-1.5 rounded-m3-sm px-2 text-xs font-semibold transition-colors",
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
