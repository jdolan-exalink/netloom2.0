import { useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { X } from "lucide-react";
import type { LocationRule, NetworkRule, RangeRule, RuleAction } from "@/api/posture-checks";
import { Input } from "@/components/ui/input";
import { COUNTRY_CODES, countryName } from "@/lib/countries";

/** Desktop platforms where the apps can see running processes. */
export const PROCESS_PLATFORMS = [
  { key: "windows", label: "Windows", placeholder: "C:\\Program Files\\EDR\\agent.exe" },
  { key: "macos", label: "macOS", placeholder: "/Applications/EDR.app/Contents/MacOS/agent" },
  { key: "linux", label: "Linux", placeholder: "falcon-sensor" },
] as const;

const IPV4 = /^(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(\.(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}$/;

/** "10.0.0.0/8", "2001:db8::/32" or a single address (the server keeps it as /32 or /128). */
export function isCidr(text: string): boolean {
  const [addr, prefix, extra] = text.trim().split("/");
  if (extra !== undefined || !addr) return false;
  let max: number;
  if (IPV4.test(addr)) {
    max = 32;
  } else if (addr.includes(":")) {
    try {
      new URL(`http://[${addr}]/`);
    } catch {
      return false;
    }
    max = 128;
  } else {
    return false;
  }
  if (prefix === undefined) return true;
  return /^\d{1,3}$/.test(prefix) && Number(prefix) <= max;
}

const legendClass = "text-xs font-semibold uppercase tracking-wider text-on-surface-variant";

function Chips({ items, label, onRemove }: { items: string[]; label: (v: string) => string; onRemove: (v: string) => void }) {
  const { t } = useTranslation();
  if (items.length === 0) return null;
  return (
    <ul className="flex flex-wrap gap-1.5">
      {items.map((v) => (
        <li key={v} className="inline-flex items-center gap-1 rounded-full bg-surface-2 py-1 pl-3 pr-1 text-xs text-on-surface">
          <span className="break-all">{label(v)}</span>
          <button
            type="button"
            aria-label={t("postureChecks.form.remove", { value: label(v) })}
            onClick={() => onRemove(v)}
            className="inline-flex size-6 items-center justify-center rounded-full hover:bg-surface-3"
          >
            <X className="size-3.5" aria-hidden />
          </button>
        </li>
      ))}
    </ul>
  );
}

/** A text input that adds chips (Enter or "Add"); ``validate`` returns an error message or null. */
function ChipInput({ label, values, onChange, placeholder, validate }: {
  label: string;
  values: string[];
  onChange: (values: string[]) => void;
  placeholder?: string;
  validate?: (v: string) => string | null;
}) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);
  const errorId = useId();
  const add = () => {
    const value = draft.trim();
    if (!value) return;
    const problem = validate?.(value) ?? null;
    if (problem) {
      setError(problem);
      return;
    }
    if (!values.includes(value)) onChange([...values, value]);
    setDraft("");
    setError(null);
  };
  return (
    <div className="space-y-1.5">
      <div className="flex gap-2">
        <Input
          aria-label={label}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? errorId : undefined}
          value={draft}
          placeholder={placeholder}
          onChange={(e) => { setDraft(e.target.value); setError(null); }}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              add();
            }
          }}
        />
        <button
          type="button"
          onClick={add}
          aria-label={t("postureChecks.form.addAria", { what: label })}
          className="min-h-9 shrink-0 rounded-full border border-outline px-4 text-sm font-semibold text-on-surface"
        >
          {t("postureChecks.form.add")}
        </button>
      </div>
      {error && <p id={errorId} className="text-xs text-danger">{error}</p>}
      <Chips items={values} label={(v) => v} onRemove={(v) => onChange(values.filter((x) => x !== v))} />
    </div>
  );
}

function ActionChoice({ value, onChange, allowLabel, denyLabel, legend }: {
  value: RuleAction;
  onChange: (v: RuleAction) => void;
  allowLabel: string;
  denyLabel: string;
  legend: string;
}) {
  const name = useId();
  return (
    <div role="radiogroup" aria-label={legend} className="flex flex-wrap gap-x-5">
      {(["allow", "deny"] as const).map((a) => (
        <label key={a} className="flex min-h-11 cursor-pointer items-center gap-2 text-sm text-on-surface">
          <input type="radio" name={name} checked={value === a} onChange={() => onChange(a)} />
          {a === "allow" ? allowLabel : denyLabel}
        </label>
      ))}
    </div>
  );
}

/** Ubicación: allow only, or block, countries (by the device's public IP). */
export function LocationFields({ value, onChange }: { value: LocationRule; onChange: (v: LocationRule) => void }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language || "es";
  const options = useMemo(
    () => COUNTRY_CODES.map((code) => ({ code, name: countryName(code, lang) })).sort((a, b) => a.name.localeCompare(b.name, lang)),
    [lang],
  );
  const name = (code: string) => `${countryName(code, lang)} (${code})`;
  return (
    <fieldset className="space-y-2">
      <legend className={legendClass}>{t("postureChecks.form.location.title")}</legend>
      <p className="text-xs text-on-surface-variant">{t("postureChecks.form.location.hint")}</p>
      <ActionChoice
        legend={t("postureChecks.form.location.title")}
        value={value.action}
        onChange={(action) => onChange({ ...value, action })}
        allowLabel={t("postureChecks.form.location.allow")}
        denyLabel={t("postureChecks.form.location.deny")}
      />
      <select
        aria-label={t("postureChecks.form.location.add")}
        value=""
        onChange={(e) => e.target.value && onChange({ ...value, countries: [...value.countries, e.target.value] })}
        className="h-9 w-full rounded-md border border-outline-variant bg-transparent px-3 text-sm text-on-surface"
      >
        <option value="">{t("postureChecks.form.location.add")}</option>
        {options.filter((o) => !value.countries.includes(o.code)).map((o) => (
          <option key={o.code} value={o.code}>{o.name} ({o.code})</option>
        ))}
      </select>
      <Chips items={value.countries} label={name} onRemove={(c) => onChange({ ...value, countries: value.countries.filter((x) => x !== c) })} />
    </fieldset>
  );
}

const EMPTY_RANGE: RangeRule = { action: "allow", cidrs: [] };

/** Red: CIDR ranges for the public source IP and for the local networks the app reports. */
export function NetworkFields({ value, onChange }: { value: NetworkRule; onChange: (v: NetworkRule) => void }) {
  const { t } = useTranslation();
  const part = (key: "public" | "local") => {
    const range = value[key] ?? EMPTY_RANGE;
    const set = (r: RangeRule) => onChange({ ...value, [key]: r });
    const title = t(`postureChecks.form.network.${key}`);
    return (
      <div key={key} className="space-y-1.5">
        <p className="text-sm font-semibold text-on-surface">{title}</p>
        <p className="text-xs text-on-surface-variant">{t(`postureChecks.form.network.${key}Hint`)}</p>
        <ActionChoice
          legend={title}
          value={range.action}
          onChange={(action) => set({ ...range, action })}
          allowLabel={t("postureChecks.form.network.allow")}
          denyLabel={t("postureChecks.form.network.deny")}
        />
        <ChipInput
          label={t("postureChecks.form.network.cidrLabel", { what: title })}
          values={range.cidrs}
          onChange={(cidrs) => set({ ...range, cidrs })}
          placeholder={key === "public" ? "181.10.0.0/16" : "192.168.1.0/24"}
          validate={(v) => (isCidr(v) ? null : t("postureChecks.form.network.invalid", { value: v }))}
        />
      </div>
    );
  };
  return (
    <fieldset className="space-y-3">
      <legend className={legendClass}>{t("postureChecks.form.network.title")}</legend>
      {part("public")}
      {part("local")}
    </fieldset>
  );
}

/** Procesos: per desktop platform, names or paths that must be running. */
export function ProcessFields({ value, onChange }: { value: Record<string, string[]>; onChange: (v: Record<string, string[]>) => void }) {
  const { t } = useTranslation();
  return (
    <fieldset className="space-y-2">
      <legend className={legendClass}>{t("postureChecks.form.processes.title")}</legend>
      <p className="text-xs text-on-surface-variant">{t("postureChecks.form.processes.hint")}</p>
      {PROCESS_PLATFORMS.map((p) => (
        <div key={p.key} className="space-y-1">
          <p className="text-sm text-on-surface">{p.label}</p>
          <ChipInput
            label={t("postureChecks.form.processes.label", { platform: p.label })}
            values={value[p.key] ?? []}
            onChange={(names) => onChange({ ...value, [p.key]: names })}
            placeholder={p.placeholder}
            validate={(v) => (v.length > 512 ? t("postureChecks.form.processes.tooLong") : null)}
          />
        </div>
      ))}
    </fieldset>
  );
}
