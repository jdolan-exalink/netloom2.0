import i18n from "i18next";

/** Shared date formatting for the Personas screens. */
export function formatDate(dateStr: string | null): string {
  if (!dateStr) return i18n.t("time.never");
  return new Date(dateStr).toLocaleString();
}
