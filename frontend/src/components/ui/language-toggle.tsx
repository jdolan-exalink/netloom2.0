import { useTranslation } from "react-i18next";
import { LANGUAGES, setLanguage, type Language } from "@/i18n";
import { cn } from "@/lib/utils";

/** ES / EN switch, shared by the user menu and the login screen. */
export function LanguageToggle({ className }: { className?: string }) {
  const { t, i18n } = useTranslation();
  return (
    <div
      role="radiogroup"
      aria-label={t("user.language")}
      className={cn("grid grid-cols-2 gap-1 rounded-m3-md bg-surface-dim p-1", className)}
    >
      {LANGUAGES.map((lang: Language) => {
        const active = i18n.language === lang;
        return (
          <button
            key={lang}
            type="button"
            role="radio"
            aria-checked={active}
            onClick={() => setLanguage(lang)}
            className={cn(
              "min-h-11 rounded-m3-sm px-3 text-xs font-semibold transition-colors focus-visible:ring-2 focus-visible:ring-primary focus-visible:outline-none",
              active
                ? "bg-primary-container text-on-primary-container"
                : "text-on-surface-variant hover:bg-surface-2",
            )}
          >
            {t(`language.${lang}`)}
          </button>
        );
      })}
    </div>
  );
}
