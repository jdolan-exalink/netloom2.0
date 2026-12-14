import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { AutoBackups } from "./BackupPage";
import type { BackupInfo } from "@/api/system";

const base: BackupInfo = {
  supported: true,
  engine: "sqlite",
  message: null,
  auto: {
    enabled: true,
    status: "ok",
    schedule_hour: 3,
    keep: 14,
    last_success_at: 1765594800,
    last_failure_at: null,
    last_error: null,
    last_file: "auto-20251213-030000.db",
    next_run_at: 1765681200,
    message: null,
  },
  backups: [
    { name: "auto-20251213-030000.db", size: 204800, modified_at: 1765594800, kind: "auto" },
    { name: "pre-deploy-20251212-222321.db", size: 1024, modified_at: 1765500000, kind: "pre-deploy" },
  ],
};

describe("AutoBackups", () => {
  it("shows schedule, retention, last backup and the server-side files", () => {
    render(<AutoBackups info={base} />);
    expect(screen.getByText("Todos los días a las 03:00")).toBeInTheDocument();
    expect(screen.getByText("Se guardan 14 copias")).toBeInTheDocument();
    expect(screen.getByText("Al día")).toBeInTheDocument();
    expect(screen.getAllByText("auto-20251213-030000.db").length).toBeGreaterThan(0);
    expect(screen.getByText("Automática")).toBeInTheDocument();
    expect(screen.getByText("Antes de actualizar")).toBeInTheDocument();
    expect(screen.getByText("200.0 KB")).toBeInTheDocument();
  });

  it("shows the last error when the automatic backup is failing", () => {
    render(
      <AutoBackups
        info={{ ...base, backups: [], auto: { ...base.auto!, status: "failed", last_error: "disk full", last_failure_at: 1765594800 } }}
      />,
    );
    expect(screen.getByText("Con error")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("disk full");
    expect(screen.getByText("Todavía no hay copias en el servidor.")).toBeInTheDocument();
  });
});
