import { ChevronDown, KeyRound, LogOut, ShieldCheck } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router-dom";
import { LanguageToggle } from "@/components/ui/language-toggle";
import { ThemePicker } from "@/components/ui/theme-picker";
import { useAuth } from "@/contexts/AuthContext";
import { MfaDialog } from "@/components/auth/MfaDialog";
import { roleOf } from "@/lib/roles";
import { cn } from "@/lib/utils";

export function UserMenu() {
  const { t } = useTranslation();
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [mfaOpen, setMfaOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setOpen(false);
      buttonRef.current?.focus();
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const name = user?.username?.trim() || t("user.account");
  const initial = name.charAt(0).toUpperCase();
  const role = roleOf(user);
  const handleLogout = async () => {
    setOpen(false);
    await logout();
    navigate("/login", { replace: true });
  };

  return (
    <div ref={rootRef} className="relative">
      <button
        ref={buttonRef}
        type="button"
        aria-label={t("user.menu")}
        aria-expanded={open}
        aria-haspopup="dialog"
        aria-controls="user-menu-panel"
        onClick={() => setOpen((v) => !v)}
        className="flex min-h-11 items-center gap-2 rounded-full border border-outline-variant px-2 pr-3 text-on-surface hover:bg-surface-2"
      >
        <span className="flex size-7 items-center justify-center rounded-full bg-primary/15 text-xs font-bold text-primary" aria-hidden>
          {initial}
        </span>
        <span className="max-w-32 truncate text-xs font-semibold" title={name}>{name}</span>
        <ChevronDown className={cn("size-3.5 text-muted-fg transition-transform", open && "rotate-180")} aria-hidden />
      </button>

      {open && (
        <div
          id="user-menu-panel"
          role="dialog"
          aria-label={t("user.menu")}
          onBlur={(e) => {
            // Close when keyboard focus leaves the menu (Tab past the last item).
            if (e.relatedTarget && !rootRef.current?.contains(e.relatedTarget as Node)) setOpen(false);
          }}
          className="absolute right-0 z-50 mt-2 w-64 rounded-m3-lg border border-outline-variant bg-surface-1 p-2 shadow-2xl">
          {/* Identity first: who this panel belongs to, before any preference. */}
          <div className="mb-2 flex items-center gap-3 rounded-m3-md bg-surface-2 px-3 py-3">
            <span
              className="flex size-10 shrink-0 items-center justify-center rounded-full bg-primary/15 text-sm font-extrabold text-primary"
              aria-hidden
            >
              {initial}
            </span>
            <div className="min-w-0">
              <p className="truncate text-sm font-bold text-on-surface">{name}</p>
              <p className="truncate text-xs text-muted-fg">
                {!user?.is_admin ? t("user.member") : role === "admin" ? t("user.admin") : t(`security.roles.${role}`)}
              </p>
            </div>
          </div>

          <p className="px-2 pb-1 text-[10px] font-bold uppercase tracking-[0.14em] text-muted-fg">{t("user.language")}</p>
          <LanguageToggle className="mb-2" />

          <p className="px-2 pb-1 text-[10px] font-bold uppercase tracking-[0.14em] text-muted-fg">{t("user.theme")}</p>
          <ThemePicker className="mb-1" />

          <div className="my-1 border-t border-outline-variant" />
          <Link
            to="/change-password"
            onClick={() => setOpen(false)}
            className="flex min-h-10 items-center gap-2 rounded-m3-md px-2 text-sm text-on-surface hover:bg-surface-2"
          >
            <KeyRound className="size-4 text-muted-fg" aria-hidden />
            {t("user.changePassword")}
          </Link>
          <button
            type="button"
            onClick={() => {
              setOpen(false);
              setMfaOpen(true);
            }}
            className="flex min-h-10 w-full items-center gap-2 rounded-m3-md px-2 text-left text-sm text-on-surface hover:bg-surface-2"
          >
            <ShieldCheck className="size-4 text-muted-fg" aria-hidden />
            <span className="flex-1">{t("user.security")}</span>
            {user?.totp_enabled && <span className="size-2 rounded-full bg-success" aria-hidden />}
          </button>
          <button
            type="button"
            onClick={handleLogout}
            className="flex min-h-10 w-full items-center gap-2 rounded-m3-md px-2 text-left text-sm text-danger hover:bg-danger/10"
          >
            <LogOut className="size-4" aria-hidden />
            {t("user.logout")}
          </button>
        </div>
      )}
      <MfaDialog open={mfaOpen} onOpenChange={setMfaOpen} />
    </div>
  );
}
