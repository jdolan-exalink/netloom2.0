import { useTranslation } from "react-i18next";

/** Placeholder rows shown while a list loads, instead of an "empty" message. */
export function LoadingRows({ rows = 5, label }: { rows?: number; label?: string }) {
  const { t } = useTranslation();
  return (
    <div role="status" aria-live="polite" className="space-y-3 px-6 py-6">
      <span className="sr-only">{label ?? t("common.loading")}</span>
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} aria-hidden="true" className="h-10 animate-pulse rounded-m3-sm bg-surface-2" />
      ))}
    </div>
  );
}

/** A failed query: what happened and a way to try again. */
export function ErrorState({ message, onRetry }: { message?: string; onRetry?: () => void }) {
  const { t } = useTranslation();
  return (
    <div role="alert" className="flex flex-col items-center gap-3 px-6 py-12 text-center">
      <p className="text-sm font-semibold text-danger">{t("common.loadError")}</p>
      {message && <p className="max-w-prose text-sm text-on-surface-variant">{message}</p>}
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="min-h-11 rounded-full border border-outline px-5 text-sm font-semibold text-on-surface hover:bg-surface-2"
        >
          {t("common.retry")}
        </button>
      )}
    </div>
  );
}

/** Nothing to show yet, with an optional next step. */
export function EmptyState({ message, action }: { message: string; action?: React.ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-4 px-6 py-12 text-center">
      <p className="text-sm text-on-surface-variant">{message}</p>
      {action}
    </div>
  );
}

interface QueryLike {
  isLoading: boolean;
  isError: boolean;
  error?: unknown;
  refetch?: () => unknown;
}

/** Loading → skeleton, error → message + retry, otherwise the children. */
export function QueryState({ query, rows, children }: { query: QueryLike; rows?: number; children: React.ReactNode }) {
  if (query.isLoading) return <LoadingRows rows={rows} />;
  if (query.isError) {
    const err = query.error as { response?: { data?: { detail?: unknown } }; message?: string } | undefined;
    const detail = err?.response?.data?.detail;
    return (
      <ErrorState
        message={typeof detail === "string" ? detail : err?.message}
        onRetry={query.refetch ? () => void query.refetch!() : undefined}
      />
    );
  }
  return <>{children}</>;
}
