import { useQuery } from "@tanstack/react-query";
import { Building2, Laptop, Network as NetworkIcon, Search, User, type LucideIcon } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router-dom";
import { networksApi } from "@/api/networks";
import { peersApi } from "@/api/peers";
import { usersApi } from "@/api/users";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { cn } from "@/lib/utils";
import { FULL_ACCESS, visibleSections, type NavAccess } from "./nav";

interface Item {
  id: string;
  label: string;
  hint: string;
  to: string;
  icon: LucideIcon;
  kind: "page" | "device" | "person" | "network";
}

/** Fold accents and case: "práctica" matches "practica". */
export function fold(s: string): string {
  return s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
}

const LIMIT = 8;
const KIND_ORDER: Record<Item["kind"], number> = { page: 0, device: 1, person: 2, network: 3 };

/** Ctrl K / ⌘K: jump to any page, device, person or network. */
export function CommandPalette({ access = FULL_ACCESS }: { access?: NavAccess }) {
  const [open, setOpen] = useState(false);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    const onOpen = () => setOpen(true);
    window.addEventListener("netloom:palette", onOpen);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("netloom:palette", onOpen);
    };
  }, []);

  // The body (and its queries) only exists while open.
  return open ? <PaletteBody access={access} onClose={() => setOpen(false)} /> : null;
}

function PaletteBody({ onClose, access }: { onClose: () => void; access: NavAccess }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);
  const listRef = useRef<HTMLUListElement>(null);

  // Cached queries are reused when those pages were already open.
  const peers = useQuery({ queryKey: ["peers"], queryFn: () => peersApi.list().then((r) => r.data) });
  const users = useQuery({ queryKey: ["users"], queryFn: () => usersApi.list().then((r) => r.data) });
  const networks = useQuery({ queryKey: ["networks"], queryFn: () => networksApi.list().then((r) => r.data) });

  const items = useMemo<Item[]>(() => {
    const pages: Item[] = visibleSections(access).flatMap((s) =>
      s.routes.map((r) => ({
        id: `page:${r.path}`,
        label: t(r.labelKey),
        hint: t(s.labelKey),
        to: r.path,
        icon: s.icon,
        kind: "page" as const,
      })),
    );
    const devices: Item[] = (peers.data ?? [])
      .filter((p) => !p.is_system)
      .map((p) => ({
        id: `device:${p.id}`,
        label: p.name,
        hint: p.assigned_ip.split("/")[0],
        to: `/peers/${p.id}`,
        icon: p.peer_type === "branch_office" ? Building2 : Laptop,
        kind: "device" as const,
      }));
    const people: Item[] = (users.data ?? []).map((u) => ({
      id: `person:${u.id}`,
      label: u.username,
      hint: u.email ?? t("palette.person"),
      to: `/users?q=${encodeURIComponent(u.username)}`,
      icon: User,
      kind: "person" as const,
    }));
    const nets: Item[] = (networks.data ?? []).map((n) => ({
      id: `network:${n.id}`,
      label: n.name,
      hint: n.subnet,
      to: `/networks?q=${encodeURIComponent(n.name)}`,
      icon: NetworkIcon,
      kind: "network" as const,
    }));
    return [...pages, ...devices, ...people, ...nets];
  }, [peers.data, users.data, networks.data, t, access]);

  const results = useMemo(() => {
    const needle = fold(q.trim());
    if (!needle) return items.filter((i) => i.kind === "page");
    const scored = items
      .map((i) => {
        const label = fold(i.label);
        const hint = fold(i.hint);
        const score = label.startsWith(needle) ? 0 : label.includes(needle) ? 1 : hint.includes(needle) ? 2 : -1;
        return { i, score };
      })
      .filter((x) => x.score >= 0)
      // Ties: pages, then devices (what people look for most), then people and networks.
      .sort((a, b) => a.score - b.score || KIND_ORDER[a.i.kind] - KIND_ORDER[b.i.kind] || a.i.label.localeCompare(b.i.label));
    // Keep each kind short so one long list doesn't push the others out.
    const perKind = new Map<string, number>();
    return scored
      .filter(({ i }) => {
        const n = (perKind.get(i.kind) ?? 0) + 1;
        perKind.set(i.kind, n);
        return n <= LIMIT;
      })
      .map((x) => x.i);
  }, [items, q]);

  useEffect(() => setActive(0), [q]);

  const go = (item: Item | undefined) => {
    if (!item) return;
    onClose();
    navigate(item.to);
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActive((a) => Math.min(a + 1, results.length - 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((a) => Math.max(a - 1, 0));
    } else if (e.key === "Enter") {
      e.preventDefault();
      go(results[active]);
    }
  };

  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>(`[data-index="${active}"]`)?.scrollIntoView?.({ block: "nearest" });
  }, [active]);

  return (
    <Dialog open onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="top-[15%] max-w-xl translate-y-0 gap-0 p-0">
        <DialogTitle className="sr-only">{t("palette.title")}</DialogTitle>
        <DialogDescription className="sr-only">{t("palette.hint")}</DialogDescription>
        <div className="flex items-center gap-2 border-b border-outline-variant px-4">
          <Search className="size-4 shrink-0 text-on-surface-variant" aria-hidden />
          <input
            autoFocus
            role="combobox"
            aria-expanded="true"
            aria-controls="palette-results"
            aria-activedescendant={results[active] ? `palette-${results[active].id}` : undefined}
            aria-label={t("palette.title")}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder={t("palette.placeholder")}
            className="min-h-14 w-full bg-transparent text-base text-on-surface outline-none placeholder:text-muted-fg"
          />
        </div>
        <ul id="palette-results" role="listbox" ref={listRef} aria-label={t("palette.results")} className="max-h-[50vh] overflow-y-auto p-2">
          {results.length === 0 ? (
            <li className="px-3 py-6 text-center text-sm text-on-surface-variant">{t("palette.empty")}</li>
          ) : (
            results.map((item, i) => {
              const Icon = item.icon;
              return (
                <li
                  key={item.id}
                  id={`palette-${item.id}`}
                  data-index={i}
                  role="option"
                  aria-selected={i === active}
                  onMouseEnter={() => setActive(i)}
                  onClick={() => go(item)}
                  className={cn(
                    "flex min-h-11 cursor-pointer items-center gap-3 rounded-m3-md px-3 py-2",
                    i === active ? "bg-primary/15" : "hover:bg-surface-2",
                  )}
                >
                  <Icon className="size-4 shrink-0 text-on-surface-variant" aria-hidden />
                  <span className="min-w-0 flex-1 truncate text-sm font-semibold text-on-surface">{item.label}</span>
                  <span className="truncate text-xs text-on-surface-variant">{item.hint}</span>
                  <span className="shrink-0 rounded-full bg-surface-2 px-2 py-0.5 text-[11px] font-bold text-on-surface-variant">
                    {t(`palette.kind.${item.kind}`)}
                  </span>
                </li>
              );
            })
          )}
        </ul>
        <p className="border-t border-outline-variant px-4 py-2 text-xs text-muted-fg">{t("palette.hint")}</p>
      </DialogContent>
    </Dialog>
  );
}
