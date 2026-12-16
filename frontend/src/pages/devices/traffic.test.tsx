import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { setLanguage } from "@/i18n";
import type { Peer, PeerMetrics } from "@/types/peer";
import { DeviceTraffic } from "./DeviceTraffic";

// jsdom has no ResizeObserver (recharts' ResponsiveContainer needs one).
vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });

const api = vi.hoisted(() => ({ getMetrics: vi.fn() }));
vi.mock("@/api/peers", () => ({ peersApi: api }));

const NOW = Date.parse("2026-12-16T10:30:30Z");
const TZ = Intl.DateTimeFormat().resolvedOptions().timeZone;

const PEER = {
  id: 7, name: "ana-nb", peer_type: "roadwarrior", is_online: false, last_handshake: 0,
} as Peer;

function metrics(p: Partial<PeerMetrics> = {}): PeerMetrics {
  return {
    range: "24h", tz: "UTC", bucket_seconds: 1800, sample_interval: 60,
    buckets: [
      { ts: "2026-12-16T09:30:00Z", rx: 0, tx: 0, connected_ratio: null },
      { ts: "2026-12-16T10:00:00Z", rx: 1024, tx: 2048, connected_ratio: 1 },
      { ts: "2026-12-16T10:30:00Z", rx: 512, tx: 0, connected_ratio: 0 },
    ],
    totals: { rx: 1536, tx: 2048, connected_ratio: 0.5 },
    last_handshake: 0, last_connected_at: "2026-12-16T08:30:00Z", ...p,
  };
}

function show(peer: Partial<Peer> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <DeviceTraffic peer={{ ...PEER, ...peer }} now={NOW} />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  act(() => setLanguage("es"));
  api.getMetrics.mockReset();
  api.getMetrics.mockImplementation((_id: number, range: string) => Promise.resolve({ data: metrics({ range: range as PeerMetrics["range"] }) }));
});

describe("Traffic card in the device detail", () => {
  it("asks for the last 24 h and shows totals and the last connection", async () => {
    show();
    expect(await screen.findByText("1.5 KB")).toBeInTheDocument();
    expect(api.getMetrics).toHaveBeenCalledWith(7, "24h", TZ);
    expect(screen.getByText("2 KB")).toBeInTheDocument();
    expect(screen.getByText("50 %")).toBeInTheDocument();
    expect(screen.getByText("hace 2 h")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "24 h" })).toHaveAttribute("aria-pressed", "true");
  });

  it("draws one block per bucket for the connected periods", async () => {
    show();
    const strip = await screen.findByRole("img", { name: "Períodos conectado" });
    expect(strip.children).toHaveLength(3);
    expect(strip.children[0]).toHaveAttribute("title", expect.stringContaining("sin datos"));
    expect(strip.children[1]).toHaveAttribute("title", expect.stringContaining("conectado 100 %"));
  });

  it("changes the range", async () => {
    show();
    await screen.findByText("1.5 KB");
    await userEvent.click(screen.getByRole("button", { name: "7 días" }));
    expect(api.getMetrics).toHaveBeenLastCalledWith(7, "7d", TZ);
    expect(screen.getByRole("button", { name: "7 días" })).toHaveAttribute("aria-pressed", "true");
  });

  it("says connected now for an online device and uses the live handshake", async () => {
    show({ is_online: true, last_handshake: NOW / 1000 - 30 });
    expect(await screen.findByText("Ahora")).toBeInTheDocument();
  });

  it("prefers the newest of the device's handshake and the stored history", async () => {
    show({ last_handshake: NOW / 1000 - 600 });
    expect(await screen.findByText("hace 10 min")).toBeInTheDocument();
  });

  it("uses the live handshake the metrics call returns when it is newer than the history", async () => {
    // Offline now, the device row is stale (no handshake), the hub saw one 5 min ago, stored history 2 h ago.
    api.getMetrics.mockResolvedValue({ data: metrics({ last_handshake: NOW / 1000 - 300 }) });
    show({ is_online: false, last_handshake: 0 });
    expect(await screen.findByText("hace 5 min")).toBeInTheDocument();
    expect(screen.queryByText("hace 2 h")).not.toBeInTheDocument();
  });

  it("without data says so", async () => {
    api.getMetrics.mockResolvedValue({ data: metrics({
      buckets: [{ ts: "2026-12-16T10:30:00Z", rx: 0, tx: 0, connected_ratio: null }],
      totals: { rx: 0, tx: 0, connected_ratio: null }, last_connected_at: null,
    }) });
    show();
    expect(await screen.findByText("Todavía no hay datos de este período.")).toBeInTheDocument();
    expect(screen.getByText("Nunca")).toBeInTheDocument();
  });
});
