import { useEffect, useRef, useState } from "react";
import { enrollmentApi } from "@/api/enrollment";
import { peersApi } from "@/api/peers";
import type { Peer } from "@/types/peer";

export type JoinState = "waiting" | "joined" | "pending" | "timeout";

export interface JoinWatch {
  state: JoinState;
  peer: Peer | null;
  /** After a timeout: wait again (keeps the starting point, so a device that joined meanwhile still counts). */
  retry: () => void;
}

/**
 * Waits for a device to join with an enrollment key. At the start it notes the key's uses and the
 * devices that already exist; then it asks for the key every `intervalMs`. When the uses go up it
 * looks for the newest device that was not there before. Stops on unmount and after `timeoutMs`.
 */
export function useJoinWatcher(keyId: number | null, opts: { intervalMs?: number; timeoutMs?: number } = {}): JoinWatch {
  const intervalMs = opts.intervalMs ?? 3000;
  const timeoutMs = opts.timeoutMs ?? 15 * 60 * 1000;
  const [state, setState] = useState<JoinState>("waiting");
  const [peer, setPeer] = useState<Peer | null>(null);
  const [round, setRound] = useState(0);
  const start = useRef<{ keyId: number; uses: number; known: Set<number> } | null>(null);

  useEffect(() => {
    if (keyId === null) return;
    if (start.current?.keyId !== keyId) start.current = null;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const began = Date.now();
    setState("waiting");
    setPeer(null);

    const tick = async () => {
      try {
        if (start.current === null) {
          const [keys, peers] = await Promise.all([enrollmentApi.list(), peersApi.list()]);
          if (stopped) return;
          start.current = {
            keyId,
            uses: keys.data.find((k) => k.id === keyId)?.uses ?? 0,
            known: new Set(peers.data.map((p) => p.id)),
          };
        } else {
          const keys = await enrollmentApi.list();
          if (stopped) return;
          const uses = keys.data.find((k) => k.id === keyId)?.uses ?? 0;
          if (uses > start.current.uses) {
            const peers = await peersApi.list();
            if (stopped) return;
            const known = start.current.known;
            const fresh = peers.data.filter((p) => !known.has(p.id)).sort((a, b) => b.id - a.id)[0];
            if (fresh) {
              setPeer(fresh);
              setState(fresh.approval_status === "pending" ? "pending" : "joined");
              return;
            }
          }
        }
      } catch {
        /* the server may be busy: try again on the next round */
      }
      if (stopped) return;
      if (Date.now() - began >= timeoutMs) {
        setState("timeout");
        return;
      }
      timer = setTimeout(tick, intervalMs);
    };
    void tick();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [keyId, intervalMs, timeoutMs, round]);

  return { state, peer, retry: () => setRound((r) => r + 1) };
}
