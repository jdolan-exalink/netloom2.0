/**
 * Same shape the hub accepts (it normalizes with IDNA): an exact name or a leading `*.`, at least
 * two labels, no scheme, path, port or spaces, and no all-digit top-level label.
 */
export function isValidDomain(value: string): boolean {
  let v = value.trim().replace(/\.$/, "");
  if (!v || /[\s/:@?#\\]/.test(v)) return false;
  if (v.startsWith("*.")) v = v.slice(2);
  if (v.includes("*")) return false;
  const labels = v.split(".");
  if (labels.length < 2 || v.length > 253) return false;
  if (labels.some((l) => !l || l.length > 63 || l.startsWith("-") || l.endsWith("-") || l.includes("_"))) return false;
  return !/^\d+$/.test(labels[labels.length - 1]);
}
