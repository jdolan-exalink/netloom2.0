import { CheckCircle2, Clock } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { useJoinWatcher, type WatchedKey } from "./useJoinWatcher";

/** Under the install command: waits live until a device uses the key, then says which one. */
export function JoinWaiter({ enrollKey, onNavigate }: { enrollKey: WatchedKey; onNavigate?: () => void }) {
  const { t } = useTranslation();
  const { state, peer, retry } = useJoinWatcher(enrollKey);
  const box = "flex flex-col gap-2 rounded-m3-md border border-outline-variant bg-surface-2 px-4 py-3 text-sm";

  if (state === "waiting") {
    return (
      <div role="status" aria-live="polite" className={box}>
        <span className="flex items-center gap-3 font-semibold text-on-surface">
          <span className="relative flex size-3" aria-hidden>
            <span className="absolute inline-flex size-full animate-ping rounded-full bg-primary opacity-60 motion-reduce:animate-none" />
            <span className="relative inline-flex size-3 rounded-full bg-primary" />
          </span>
          {t("enrollmentKeys.join.waiting")}
        </span>
        <span className="text-xs text-on-surface-variant">{t("enrollmentKeys.join.waitingHint")}</span>
      </div>
    );
  }
  if (state === "timeout") {
    return (
      <div role="status" className={box}>
        <span className="flex items-center gap-2 font-semibold text-on-surface">
          <Clock className="size-4" aria-hidden />
          {t("enrollmentKeys.join.timeout")}
        </span>
        <button type="button" onClick={retry} className="self-start rounded-full border border-outline px-4 py-1.5 text-xs font-semibold text-on-surface hover:bg-surface-1">
          {t("enrollmentKeys.join.keepWaiting")}
        </button>
      </div>
    );
  }
  return (
    <div role="status" aria-live="polite" className={box}>
      <span className="flex items-center gap-2 font-semibold text-on-surface">
        <CheckCircle2 className={state === "joined" ? "size-4 text-success" : "size-4 text-warning"} aria-hidden />
        {t(state === "joined" ? "enrollmentKeys.join.joined" : "enrollmentKeys.join.pending", { name: peer?.name ?? "" })}
      </span>
      {peer && (
        <span className="font-mono text-xs text-on-surface-variant">{peer.assigned_ip}</span>
      )}
      {peer && (
        <Link to={`/peers/${peer.id}`} onClick={onNavigate} className="self-start text-xs font-semibold text-primary underline-offset-2 hover:underline">
          {t(state === "joined" ? "enrollmentKeys.join.viewDevice" : "enrollmentKeys.join.review")}
        </Link>
      )}
    </div>
  );
}
