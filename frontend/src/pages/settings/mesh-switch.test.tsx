import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { MeshSwitch } from "./MeshSwitch";

describe("MeshSwitch", () => {
  it("explains what mesh does and toggles it", async () => {
    const onChange = vi.fn();
    render(<MeshSwitch value={false} onChange={onChange} />);
    expect(screen.getByText(/directo entre equipos/i)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("switch", { name: "Modo mesh (P2P)" }));
    expect(onChange).toHaveBeenCalledWith(true);
  });
});
