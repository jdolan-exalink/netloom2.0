import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { setLanguage } from "@/i18n";
import { AuditTab, parseChanges } from "./AuditTab";

const auditApi = vi.hoisted(() => ({ list: vi.fn() }));
const usersApi = vi.hoisted(() => ({ list: vi.fn() }));
vi.mock("@/api/audit", () => ({ auditApi }));
vi.mock("@/api/users", () => ({ usersApi }));

const ENTRIES = [
  {
    id: 2, timestamp: "2026-12-13T12:00:00", user_id: 1, action: "peer.update", target_type: "peer", target_id: 12,
    details: null, ip_address: null,
    changes: JSON.stringify({ name: { old: "amalia", new: "amalia-nb" }, dns: { old: null, new: "10.0.0.1" } }),
  },
  { id: 1, timestamp: "2026-12-13T11:00:00", user_id: null, action: "auth.login", target_type: null, target_id: null,
    details: null, ip_address: null, changes: null },
];

function renderTab() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AuditTab />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  act(() => setLanguage("es"));
  auditApi.list.mockResolvedValue({ data: ENTRIES });
  usersApi.list.mockResolvedValue({ data: [{ id: 1, username: "admin" }] });
});

describe("Auditoría", () => {
  it("summarises edits and expands them into a before/after diff", async () => {
    renderTab();
    expect(await screen.findByText("peer.update")).toBeInTheDocument();
    expect(screen.getByText("2 campos")).toBeInTheDocument();
    expect(await screen.findByText("admin")).toBeInTheDocument();
    expect(screen.getByText("sistema")).toBeInTheDocument();
    // Entries without changes or details cannot expand.
    expect(screen.getAllByRole("button")).toHaveLength(1);

    await userEvent.click(screen.getByRole("button", { name: "peer.update peer #12" }));
    const diff = screen.getByLabelText("Cambios de peer.update");
    expect(within(diff).getByText("name")).toBeInTheDocument();
    expect(within(diff).getByText("amalia")).toHaveAttribute("data-diff", "old");
    expect(within(diff).getByText("amalia-nb")).toHaveAttribute("data-diff", "new");
    expect(within(diff).getByText("(vacío)")).toHaveAttribute("data-diff", "old");
    expect(within(diff).getByText("10.0.0.1")).toHaveAttribute("data-diff", "new");
  });

  it("ignores malformed or empty change payloads", () => {
    expect(parseChanges("not json")).toBeNull();
    expect(parseChanges("{}")).toBeNull();
    expect(parseChanges(null)).toBeNull();
  });
});
