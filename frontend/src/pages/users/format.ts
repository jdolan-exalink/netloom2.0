/** Shared date formatting for the Personas screens. */
export function formatDate(dateStr: string | null): string {
  if (!dateStr) return "Nunca";
  return new Date(dateStr).toLocaleString();
}
