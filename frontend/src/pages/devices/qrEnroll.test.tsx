import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QrEnrollDialog } from "./QrEnrollDialog";

const api = vi.hoisted(() => ({ list: vi.fn(), create: vi.fn(), revoke: vi.fn(), installInfo: vi.fn(), createQr: vi.fn() }));
vi.mock("@/api/enrollment", async (orig) => ({ ...(await orig<typeof import("@/api/enrollment")>()), enrollmentApi: api }));
vi.mock("@/api/overlays", () => ({
  overlaysApi: {
    list: () =>
      Promise.resolve({
        data: { default: { subnet: "100.169.0.0/16" }, overlays: [{ id: 7, name: "Planta", subnet: "10.70.0.0/24", enabled: true }] },
      }),
  },
}));

const FP = "ab".repeat(32);
const URI = `netloom://enroll?v=1&server=vpn.example.com%3A7772&fp=${FP}&key=nlek_secret&net=Planta`;

function renderDialog() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <QrEnrollDialog open onClose={() => {}} />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.createQr.mockResolvedValue({
    data: {
      id: 1, name: "Alta por QR", key: "nlek_secret", uri: URI, server: "vpn.example.com:7772", fingerprint: FP, net: "Planta",
      expires_at: "2026-12-15T12:00:00", max_uses: 1, reusable: false, status: "active",
    },
  });
});

describe("QrEnrollDialog", () => {
  it("creates a 24 h single-use key by default and shows the QR and the link", async () => {
    renderDialog();
    expect(screen.getByLabelText("Vence")).toHaveValue("24");
    await userEvent.click(screen.getByRole("button", { name: "Generar QR" }));
    expect(api.createQr).toHaveBeenCalledWith({ name: "Alta por QR", expires_in_hours: 24, overlay_id: null });

    const img = await screen.findByRole("img", { name: "Código QR de alta en NetLoom" });
    expect(img.getAttribute("src")).toMatch(/^data:image\/svg\+xml/); // drawn locally, no network
    expect(screen.getByLabelText("Enlace de alta")).toHaveTextContent(URI);
    expect(screen.getByText("vpn.example.com:7772")).toBeInTheDocument();
    expect(screen.getByText(FP)).toBeInTheDocument();
    expect(screen.getByText(/Sirve una sola vez/)).toBeInTheDocument();
  });

  it("sends the chosen expiry, name and network", async () => {
    renderDialog();
    await userEvent.type(screen.getByLabelText("Nombre (opcional)"), "Teléfono de Ana");
    await userEvent.selectOptions(screen.getByLabelText("Vence"), "1");
    await userEvent.selectOptions(await screen.findByLabelText("Red VPN"), "7");
    await userEvent.click(screen.getByRole("button", { name: "Generar QR" }));
    expect(api.createQr).toHaveBeenCalledWith({ name: "Teléfono de Ana", expires_in_hours: 1, overlay_id: 7 });
  });

  it("shows the server's reason when the QR cannot be made", async () => {
    api.createQr.mockRejectedValue({ isAxiosError: true, response: { status: 409, data: { detail: "Falta el endpoint público del servidor" } } });
    renderDialog();
    await userEvent.click(screen.getByRole("button", { name: "Generar QR" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Falta el endpoint público");
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
  });
});
