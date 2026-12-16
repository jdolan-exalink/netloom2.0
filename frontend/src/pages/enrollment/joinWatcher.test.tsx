import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, renderHook, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { JoinWaiter } from "./JoinWaiter";
import { useJoinWatcher } from "./useJoinWatcher";

const keys = vi.hoisted(() => ({ list: vi.fn() }));
vi.mock("@/api/enrollment", async (orig) => ({ ...(await orig<typeof import("@/api/enrollment")>()), enrollmentApi: keys }));
const peers = vi.hoisted(() => ({ list: vi.fn() }));
vi.mock("@/api/peers", async (orig) => ({ ...(await orig<typeof import("@/api/peers")>()), peersApi: peers }));

const KEY = { id: 7, name: "web", uses: 2 };
const key = (uses: number) => ({ data: [{ id: 7, uses }] });
const peer = (id: number, extra: Record<string, unknown> = {}) => ({
  id, name: `eq-${id}`, assigned_ip: `100.64.0.${id}`, description: "Alta con la clave «web»", ...extra,
});
const OLD = [peer(1, { description: null }), peer(2)];

let qc: QueryClient;
const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
const watch = (opts = {}) => renderHook(() => useJoinWatcher(KEY, { intervalMs: 1000, ...opts }), { wrapper });

/** Lets the pending promises and the next poll run. */
async function rounds(n: number, ms = 1000) {
  for (let i = 0; i < n; i++) await act(() => vi.advanceTimersByTimeAsync(ms));
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  qc = new QueryClient();
  peers.list.mockResolvedValue({ data: OLD });
});
afterEach(() => vi.useRealTimers());

describe("useJoinWatcher", () => {
  it("says joined when the key is used and a device joined with it shows up, and refreshes the lists", async () => {
    const invalidate = vi.spyOn(qc, "invalidateQueries");
    keys.list.mockResolvedValueOnce(key(2)).mockResolvedValue(key(3));
    const { result } = watch();
    await rounds(1);
    expect(result.current.state).toBe("waiting");
    peers.list.mockResolvedValue({ data: [...OLD, peer(9)] });
    await rounds(2);
    expect(result.current.state).toBe("joined");
    expect(result.current.peer?.id).toBe(9);
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["peers"] });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["enrollment-keys"] });
  });

  it("does not count uses the key already had", async () => {
    keys.list.mockResolvedValue(key(2));
    const { result } = watch();
    await rounds(5);
    expect(result.current.state).toBe("waiting");
    expect(peers.list).toHaveBeenCalledTimes(1);
  });

  it("still sees a join that happened while the first check failed", async () => {
    keys.list.mockRejectedValueOnce(new Error("busy")).mockResolvedValue(key(3));
    peers.list.mockResolvedValue({ data: [...OLD, peer(9)] });
    const { result } = watch();
    await rounds(3);
    expect(result.current.state).toBe("joined");
    expect(result.current.peer?.id).toBe(9);
  });

  it("ignores devices that did not join with this key", async () => {
    keys.list.mockResolvedValueOnce(key(2)).mockResolvedValue(key(3));
    const { result } = watch();
    await rounds(1);
    peers.list.mockResolvedValue({ data: [...OLD, peer(9), peer(12, { description: "Laptop de Ana" })] });
    await rounds(2);
    expect(result.current.peer?.id).toBe(9);
  });

  it("says pending when the new device waits for approval", async () => {
    keys.list.mockResolvedValueOnce(key(2)).mockResolvedValue(key(3));
    const { result } = watch();
    await rounds(1);
    peers.list.mockResolvedValue({ data: [...OLD, peer(10, { approval_status: "pending" })] });
    await rounds(2);
    expect(result.current.state).toBe("pending");
  });

  it("gives up after the timeout, even with a request that never answers", async () => {
    keys.list.mockReturnValue(new Promise(() => {}));
    const { result } = watch({ timeoutMs: 5000 });
    await rounds(6);
    expect(result.current.state).toBe("timeout");
    expect(keys.list).toHaveBeenCalledTimes(1);
  });

  it("waits again after a timeout and keeps the starting point", async () => {
    keys.list.mockResolvedValue(key(2));
    const { result } = watch({ timeoutMs: 3000 });
    await rounds(4);
    expect(result.current.state).toBe("timeout");
    keys.list.mockResolvedValue(key(3));
    peers.list.mockResolvedValue({ data: [...OLD, peer(9)] });
    act(() => result.current.retry());
    await rounds(2);
    expect(result.current.state).toBe("joined");
  });

  it("stops asking once unmounted", async () => {
    keys.list.mockResolvedValue(key(2));
    const { unmount } = watch();
    await rounds(2);
    unmount();
    const calls = keys.list.mock.calls.length;
    await rounds(5);
    expect(keys.list.mock.calls.length).toBe(calls);
  });
});

describe("JoinWaiter", () => {
  it("waits, then names the device with its IP and a link that tells the dialog to close", async () => {
    keys.list.mockResolvedValueOnce(key(2)).mockResolvedValue(key(3));
    const onNavigate = vi.fn();
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <JoinWaiter enrollKey={KEY} onNavigate={onNavigate} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByText("Esperando que el equipo se conecte…")).toBeInTheDocument();
    await rounds(1);
    peers.list.mockResolvedValue({ data: [...OLD, peer(9)] });
    await rounds(2);
    expect(screen.getByText("eq-9 se conectó")).toBeInTheDocument();
    expect(screen.getByText("100.64.0.9")).toBeInTheDocument();
    const link = screen.getByRole("link", { name: "Ver el equipo" });
    expect(link).toHaveAttribute("href", "/peers/9");
    vi.useRealTimers();
    await userEvent.click(link);
    expect(onNavigate).toHaveBeenCalled();
  });
});
