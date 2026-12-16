import { useQueryClient } from "@tanstack/react-query";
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

/** The key being watched: its id, its name and how many times it had been used when watching began. */
export interface WatchedKey {
  id: number;
  name: string;
  uses: number;
}

/** What the server writes on a device that joined with a key (enrollment_service.consume). */
export function joinedWith(peer: Peer, keyName: string): boolean {
  return peer.description === `Alta con la clave «${keyName}»`;
}

/**
 * Waits for a device to join with an enrollment key. Asks for the key every `intervalMs`; when its
 * uses go past `key.uses` it looks for the newest device the server marked as joined with this
 * key that was not there at the start. Stops on unmount and after `timeoutMs`, even if a request
 * hangs. On a join it refreshes the cached device and key lists, so the links land on fresh data.
 */
export function useJoinWatcher(key: WatchedKey | null, opts: { intervalMs?: number; timeoutMs?: number } = {}): JoinWatch {
  const intervalMs = opts.intervalMs ?? 3000;
  const timeoutMs = opts.timeoutMs ?? 15 * 60 * 1000;
  const qc = useQueryClient();
  const [state, setState] = useState<JoinState>("waiting");
  const [peer, setPeer] = useState<Peer | null>(null);
  const [round, setRound] = useState(0);
  // Devices joined with this key before watching began (null until the first answer).
  const known = useRef<{ keyId: number; ids: Set<number> } | null>(null);
  const keyId = key?.id ?? null;
  const keyName = key?.name ?? "";
  const startUses = key?.uses ?? 0;

  useEffect(() => {
    if (keyId === null) return;
    if (known.current?.keyId !== keyId) known.current = null;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    setState("waiting");
    setPeer(null);
    const deadline = setTimeout(() => {
      stopped = true;
      clearTimeout(timer);
      setState("timeout");
    }, timeoutMs);

    const tick = async () => {
      try {
        const keys = await enrollmentApi.list();
        if (stopped) return;
        const uses = keys.data.find((k) => k.id === keyId)?.uses ?? startUses;
        let peers: Peer[] | null = null;
        if (known.current === null) {
          peers = (await peersApi.list()).data;
          if (stopped) return;
          // If someone already joined before this first answer, every match may be theirs: know none.
          const before = uses === startUses ? peers.filter((p) => joinedWith(p, keyName)).map((p) => p.id) : [];
          known.current = { keyId, ids: new Set(before) };
        }
        if (uses > startUses) {
          peers ??= (await peersApi.list()).data;
          if (stopped) return;
          const ids = known.current.ids;
          const fresh = peers.filter((p) => joinedWith(p, keyName) && !ids.has(p.id)).sort((a, b) => b.id - a.id)[0];
          if (fresh) {
            stopped = true;
            clearTimeout(deadline);
            setPeer(fresh);
            setState(fresh.approval_status === "pending" ? "pending" : "joined");
            void qc.invalidateQueries({ queryKey: ["peers"] });
            void qc.invalidateQueries({ queryKey: ["enrollment-keys"] });
            return;
          }
        }
      } catch {
        /* the server may be busy: try again on the next round */
      }
      if (!stopped) timer = setTimeout(tick, intervalMs);
    };
    void tick();
    return () => {
      stopped = true;
      clearTimeout(timer);
      clearTimeout(deadline);
    };
  }, [keyId, keyName, startUses, intervalMs, timeoutMs, round, qc]);

  return { state, peer, retry: () => setRound((r) => r + 1) };
}
