import { act, render, renderHook, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { JoinWaiter } from "./JoinWaiter";
import { useJoinWatcher } from "./useJoinWatcher";

const keys = vi.hoisted(() => ({ list: vi.fn() }));
vi.mock("@/api/enrollment", async (orig) => ({ ...(await orig<typeof import("@/api/enrollment")>()), enrollmentApi: keys }));
const peers = vi.hoisted(() => ({ list: vi.fn() }));
vi.mock("@/api/peers", async (orig) => ({ ...(await orig<typeof import("@/api/peers")>()), peersApi: peers }));

const key = (uses: number) => ({ data: [{ id: 7, uses }] });
const peer = (id: number, extra: Record<string, unknown> = {}) => ({ id, name: `eq-${id}`, assigned_ip: `100.64.0.${id}`, ...extra });

/** Lets the pending promises and the next poll run. */
async function rounds(n: number, ms = 1000) {
  for (let i = 0; i < n; i++) await act(() => vi.advanceTimersByTimeAsync(ms));
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  peers.list.mockResolvedValue({ data: [peer(1), peer(2)] });
});
afterEach(() => vi.useRealTimers());

describe("useJoinWatcher", () => {
  it("says joined when the key is used and a new device shows up", async () => {
    keys.list.mockResolvedValueOnce(key(2)).mockResolvedValueOnce(key(2)).mockResolvedValue(key(3));
    const { result } = renderHook(() => useJoinWatcher(7, { intervalMs: 1000 }));
    await rounds(1);
    expect(result.current.state).toBe("waiting");
    peers.list.mockResolvedValue({ data: [peer(1), peer(2), peer(9)] });
    await rounds(3);
    expect(result.current.state).toBe("joined");
    expect(result.current.peer?.id).toBe(9);
  });

  it("does not count uses the key already had", async () => {
    keys.list.mockResolvedValue(key(2));
    const { result } = renderHook(() => useJoinWatcher(7, { intervalMs: 1000 }));
    await rounds(5);
    expect(result.current.state).toBe("waiting");
    expect(peers.list).toHaveBeenCalledTimes(1);
  });

  it("says pending when the new device waits for approval", async () => {
    keys.list.mockResolvedValueOnce(key(0)).mockResolvedValue(key(1));
    const { result } = renderHook(() => useJoinWatcher(7, { intervalMs: 1000 }));
    await rounds(1);
    peers.list.mockResolvedValue({ data: [peer(1), peer(2), peer(10, { approval_status: "pending" })] });
    await rounds(2);
    expect(result.current.state).toBe("pending");
    expect(result.current.peer?.id).toBe(10);
  });

  it("gives up after the timeout and stops asking", async () => {
    keys.list.mockResolvedValue(key(0));
    const { result } = renderHook(() => useJoinWatcher(7, { intervalMs: 1000, timeoutMs: 5000 }));
    await rounds(7);
    expect(result.current.state).toBe("timeout");
    const calls = keys.list.mock.calls.length;
    await rounds(5);
    expect(keys.list.mock.calls.length).toBe(calls);
  });

  it("stops asking once unmounted", async () => {
    keys.list.mockResolvedValue(key(0));
    const { unmount } = renderHook(() => useJoinWatcher(7, { intervalMs: 1000 }));
    await rounds(2);
    unmount();
    const calls = keys.list.mock.calls.length;
    await rounds(5);
    expect(keys.list.mock.calls.length).toBe(calls);
  });
});

describe("JoinWaiter", () => {
  it("waits, then names the device with its IP and a link to it", async () => {
    keys.list.mockResolvedValueOnce(key(0)).mockResolvedValue(key(1));
    render(
      <MemoryRouter>
        <JoinWaiter keyId={7} />
      </MemoryRouter>,
    );
    expect(screen.getByText("Esperando que el equipo se conecte…")).toBeInTheDocument();
    await rounds(1);
    peers.list.mockResolvedValue({ data: [peer(1), peer(2), peer(9)] });
    await rounds(4);
    expect(screen.getByText("eq-9 se conectó")).toBeInTheDocument();
    expect(screen.getByText("100.64.0.9")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Ver el equipo" })).toHaveAttribute("href", "/peers/9");
  });
});
